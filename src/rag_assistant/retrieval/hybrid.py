from __future__ import annotations

import hashlib
import re
import threading
import unicodedata
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from rag_shared.observability import timed

from ..interfaces import DocumentStore, Embedder, Reranker
from ..models import RetrievedChunk
from .bm25 import BM25Index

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


def _index_version(records: list[dict[str, Any]]) -> str:
    """Chunk IDs are hashes of source + text, so hashing the sorted IDs gives
    a fingerprint of the whole index content (the same in every process)."""

    return hashlib.sha256(
        "|".join(
            sorted(item["id"] for item in records)
        ).encode("utf-8")
    ).hexdigest()[:16]


@dataclass(frozen=True, slots=True)
class _IndexSnapshot:
    """One consistent view of the index: the records, the BM25 index built
    from exactly those records, and their version.

    Never modified after it is built (copy-on-write). refresh() builds a whole
    new snapshot and swaps it in with ONE assignment, so a search sees either
    the old snapshot or the new one, never half of each.
    """

    records: tuple[dict[str, Any], ...]
    by_id: Mapping[str, dict[str, Any]]
    bm25: BM25Index | None
    version: str

    @classmethod
    def build(cls, records: list[dict[str, Any]]) -> _IndexSnapshot:

        tokenized = [
            tokenize(item["text"])
            for item in records
        ]

        return cls(
            records=tuple(records),
            # Built once per refresh, not once per search.
            by_id=MappingProxyType({item["id"]: item for item in records}),
            bm25=BM25Index(tokenized) if tokenized and any(tokenized) else None,
            version=_index_version(records),
        )


class HybridRetriever:
    """Dense + BM25 search over an in-memory snapshot of the index.

    Thread-safe: searches run in parallel with each other and with refresh().
    """

    def __init__(
        self,
        store: DocumentStore,
        embedder: Embedder,
        reranker: Reranker,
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

        # Replaced only by refresh(), in one assignment (atomic in Python).
        # Readers take ONE reference (snapshot = self._snapshot) and use only it.
        self._snapshot = _IndexSnapshot.build([])

        # One refresh at a time, so an older refresh cannot finish last and
        # overwrite a newer one. Searches never take this lock.
        self._refresh_lock = threading.Lock()

        self.refresh()

    @property
    def chunk_count(self) -> int:
        """Number of indexed chunks. 0 means no documents were ingested yet."""

        return len(self._snapshot.records)

    @property
    def index_version(self) -> str:
        """Changes whenever the indexed content changes.

        Answer-cache keys include it, so re-ingesting invalidates old answers.
        """

        return self._snapshot.version

    def refresh(self) -> None:
        """Reload the index from the store and swap it in."""

        with self._refresh_lock:
            # Read the store INSIDE the lock: the refresh that finishes last
            # is also the one that read the newest data.
            snapshot = _IndexSnapshot.build(self.store.get_all())
            self._snapshot = snapshot

    def _sparse_search(
        self,
        snapshot: _IndexSnapshot,
        query: str
    ) -> list[str]:

        if snapshot.bm25 is None:
            return []

        tokens = tokenize(query)

        if not tokens:
            return []

        scores = snapshot.bm25.get_scores(tokens)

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
            snapshot.records[index]["id"]
            for index in ranked_indices
        ]

    def search(
        self,
        query: str
    ) -> list[RetrievedChunk]:

        # Documents are stored as NFC, so the question must be NFC too.
        query = unicodedata.normalize("NFC", query).strip()

        if not query:

            raise ValueError(
                "Search query cannot be empty"
            )

        # One consistent view for this whole search, even if a refresh
        # swaps in a new snapshot halfway through.
        snapshot = self._snapshot

        if not snapshot.records:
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
            sparse_ids = self._sparse_search(snapshot, query)

        # Step 4: Reciprocal Rank Fusion
        fused = reciprocal_rank_fusion(
            [
                dense_ids,
                sparse_ids
            ]
        )[:self.rerank_candidates]

        candidates: list[RetrievedChunk] = []

        for chunk_id, rrf_score in fused:

            record = snapshot.by_id.get(chunk_id)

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