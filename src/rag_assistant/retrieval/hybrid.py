from __future__ import annotations

import hashlib
import re
from collections import defaultdict

from ..models import RetrievedChunk
from ..observability import timed
from .bm25 import BM25Index
from .embeddings import LocalEmbedder
from .reranking import CrossEncoderReranker
from .store import ChromaStore

TOKEN_RE = re.compile(
    r"[\w'-]+",
    flags=re.UNICODE
)


def tokenize(text: str) -> list[str]:

    return TOKEN_RE.findall(
        text.casefold()
    )


def reciprocal_rank_fusion(
    rankings: list[list[str]],
    rrf_constant: int = 60
) -> list[tuple[str, float]]:

    """
    Merge ranked ID lists without comparing
    incompatible dense/BM25 scores.
    """

    scores: dict[str, float] = defaultdict(float)

    for ranking in rankings:

        for rank, chunk_id in enumerate(
            ranking,
            start=1
        ):

            scores[chunk_id] += (
                1.0 / (rrf_constant + rank)
            )

    return sorted(
        scores.items(),
        key=lambda item: item[1],
        reverse=True
    )


class HybridRetriever:

    def __init__(
        self,
        store: ChromaStore,
        embedder: LocalEmbedder,
        reranker: CrossEncoderReranker,
        dense_top_k: int = 20,
        bm25_top_k: int = 20,
        rerank_candidates: int = 30,
        final_top_k: int = 6,
    ) -> None:

        self.store = store
        self.embedder = embedder
        self.reranker = reranker

        self.dense_top_k = dense_top_k
        self.bm25_top_k = bm25_top_k
        self.rerank_candidates = rerank_candidates
        self.final_top_k = final_top_k

        self._records: list[dict] = []
        self._bm25: BM25Index | None = None

        # Changes whenever the indexed content changes.
        # Answer-cache keys include it, so re-ingesting invalidates old answers.
        self.index_version = ""

        self.refresh()

    @property
    def chunk_count(self) -> int:
        """Number of indexed chunks. 0 means no documents were ingested yet."""

        return len(self._records)

    def refresh(self) -> None:

        self._records = self.store.get_all()

        tokenized = [
            tokenize(item["text"])
            for item in self._records
        ]

        self._bm25 = (
            BM25Index(tokenized)
            if tokenized and any(tokenized)
            else None
        )

        # Chunk IDs are hashes of source + text, so hashing the sorted IDs
        # gives a fingerprint of the whole index content.
        self.index_version = hashlib.sha256(
            "|".join(
                sorted(item["id"] for item in self._records)
            ).encode("utf-8")
        ).hexdigest()[:16]

    def _sparse_search(
        self,
        query: str
    ) -> list[str]:

        if self._bm25 is None:
            return []

        tokens = tokenize(query)

        if not tokens:
            return []

        scores = self._bm25.get_scores(tokens)

        ranked_indices = sorted(
            (
                index
                for index, score in enumerate(scores)
                if score > 0
            ),
            key=lambda index: scores[index],
            reverse=True,
        )[:self.bm25_top_k]

        return [
            self._records[index]["id"]
            for index in ranked_indices
        ]

    def search(
        self,
        query: str
    ) -> list[RetrievedChunk]:

        query = query.strip()

        if not query:

            raise ValueError(
                "Search query cannot be empty"
            )

        if not self._records:
            return []

        # Step 1: Query embedding (fast when the embedding cache hits)
        with timed("embed"):
            query_vector = self.embedder.embed(
                [query]
            )[0]

        # Step 2: Dense retrieval
        with timed("dense"):
            dense_records = self.store.dense_search(
                query_vector,
                self.dense_top_k
            )

        dense_ids = [
            item["id"]
            for item in dense_records
        ]

        # Step 3: Sparse retrieval
        with timed("bm25"):
            sparse_ids = self._sparse_search(query)

        # Step 4: Reciprocal Rank Fusion
        fused = reciprocal_rank_fusion(
            [
                dense_ids,
                sparse_ids
            ]
        )[:self.rerank_candidates]

        by_id = {
            item["id"]: item
            for item in self._records
        }

        candidates: list[RetrievedChunk] = []

        for chunk_id, rrf_score in fused:

            record = by_id.get(chunk_id)

            if not record:
                continue

            metadata = record["metadata"]

            candidates.append(
                RetrievedChunk(
                    chunk_id=chunk_id,
                    text=record["text"],
                    source=str(
                        metadata.get("source", "unknown")
                    ),
                    page=int(
                        metadata.get("page", 0) or 0
                    ),
                    title=str(
                        metadata.get("title", "")
                    ),
                    score=rrf_score,
                )
            )

        # Step 5: Cross-encoder reranking
        with timed("rerank"):
            reranked = self.reranker.rerank(
                query,
                candidates
            )

        # Step 6: Return top results
        return reranked[:self.final_top_k]