from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from ..models import Chunk


class ChromaStore:
    """
    Persistent local Chroma collection
    with embedding-model consistency checks.
    """

    def __init__(
        self,
        path: Path,
        collection_name: str,
        embedding_model: str,
        embedding_dimension: int,
    ) -> None:

        import chromadb

        path.mkdir(
            parents=True,
            exist_ok=True
        )

        self.client = chromadb.PersistentClient(
            path=str(path)
        )

        self.embedding_model = embedding_model
        self.embedding_dimension = embedding_dimension

        self.collection = self.client.get_or_create_collection(
            name=collection_name,
            metadata={
                "hnsw:space": "cosine",
                "embedding_model": embedding_model,
                "embedding_dimension": embedding_dimension,
            },
        )

        self._validate_collection_metadata()

    def _validate_collection_metadata(self) -> None:

        metadata = self.collection.metadata or {}

        stored_model = metadata.get("embedding_model")
        stored_dimension = metadata.get("embedding_dimension")

        if self.collection.count() > 0 and (
            not stored_model or not stored_dimension
        ):

            raise ValueError(
                "The existing Chroma collection contains vectors "
                "but has no embedding-model metadata. "
                "Use a fresh collection/path to avoid "
                "mixing incompatible vectors."
            )

        if (
            stored_model
            and stored_model != self.embedding_model
        ):

            raise ValueError(
                "The existing Chroma collection was created "
                "with a different embedding model "
                f"({stored_model!r}). Configure the same model "
                "or use a new collection/path."
            )

        if (
            stored_dimension
            and int(stored_dimension) != self.embedding_dimension
        ):

            raise ValueError(
                "The existing Chroma collection has a different "
                "embedding dimension. Use the original dimension "
                "or create a new collection."
            )

    def count(self) -> int:

        return int(
            self.collection.count()
        )

    def delete_source(self, source: str) -> None:

        self.collection.delete(
            where={"source": source}
        )

    def replace_source(
        self,
        source: str,
        chunks: list[Chunk],
        vectors: np.ndarray
    ) -> None:

        if len(chunks) != len(vectors):

            raise ValueError(
                "Each chunk must have exactly one embedding"
            )

        if not chunks:

            self.delete_source(source)
            return

        # Upsert the new version first.
        # Delete stale chunk IDs only after every batch succeeds.

        previous = self.collection.get(
            where={"source": source}
        )

        previous_ids = set(
            previous.get("ids", [])
        )

        current_ids = {
            chunk.chunk_id
            for chunk in chunks
        }

        batch_size = 256

        for start in range(
            0,
            len(chunks),
            batch_size
        ):

            end = start + batch_size

            batch_chunks = chunks[start:end]

            self.collection.upsert(
                ids=[
                    chunk.chunk_id
                    for chunk in batch_chunks
                ],
                documents=[
                    chunk.text
                    for chunk in batch_chunks
                ],
                metadatas=[
                    chunk.metadata()
                    for chunk in batch_chunks
                ],
                embeddings=vectors[start:end].tolist(),
            )

        stale_ids = list(
            previous_ids - current_ids
        )

        if stale_ids:

            self.collection.delete(
                ids=stale_ids
            )

    def get_all(self) -> list[dict[str, Any]]:

        if self.count() == 0:
            return []

        data = self.collection.get(
            include=[
                "documents",
                "metadatas"
            ]
        )

        # Chroma types every field except ids as Optional (None when not in
        # `include`), so `or []` covers both "missing" and "None".
        ids = data.get("ids") or []
        documents = data.get("documents") or []
        metadatas = data.get("metadatas") or []

        return [
            {
                "id": ids[index],
                "text": documents[index] or "",
                "metadata": metadatas[index] or {},
            }
            for index in range(len(ids))
        ]

    def dense_search(
        self,
        vector: np.ndarray,
        top_k: int
    ) -> list[dict[str, Any]]:

        count = self.count()

        if count == 0:
            return []

        result = self.collection.query(
            query_embeddings=[
                vector.astype(float).tolist()
            ],
            n_results=min(top_k, count),
            include=[
                "documents",
                "metadatas",
                "distances"
            ],
        )

        ids = (result.get("ids") or [[]])[0]
        docs = (result.get("documents") or [[]])[0]
        metas = (result.get("metadatas") or [[]])[0]
        distances = (result.get("distances") or [[]])[0]

        return [
            {
                "id": ids[index],
                "text": docs[index] or "",
                "metadata": metas[index] or {},
                "distance": float(distances[index]),
            }
            for index in range(len(ids))
        ]