from __future__ import annotations

from typing import cast

import numpy as np

from rag_shared.interfaces import Cache

from ..interfaces import Embedder
from .backends import make_key


class CachedEmbedder:
    """An Embedder that wraps another Embedder (decorator pattern):
    same interface, plus a cache in front."""

    def __init__(self, embedder: Embedder, cache: Cache) -> None:
        self.embedder = embedder
        self.cache = cache

    @property
    def model_name(self) -> str:
        return getattr(self.embedder, "model_name", type(self.embedder).__name__)

    @property
    def expected_dimension(self) -> int:
        return self.embedder.expected_dimension

    def embed(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return self.embedder.embed(texts)

        keys = [make_key(self.model_name, text) for text in texts]
        vectors: list[np.ndarray | None] = self.cache.get_many(keys)

        # A vector with the wrong size (e.g. a changed dimension setting) is a miss.
        vectors = [
            vector
            if vector is not None and vector.shape == (self.expected_dimension,)
            else None
            for vector in vectors
        ]

        missing = [index for index, vector in enumerate(vectors) if vector is None]

        if missing:

            # Duplicates inside one batch are embedded once.
            unique_texts = list(dict.fromkeys(texts[index] for index in missing))
            new_vectors = self.embedder.embed(unique_texts)
            by_text = dict(zip(unique_texts, new_vectors, strict=True))

            for index in missing:
                vectors[index] = by_text[texts[index]]

            self.cache.set_many(
                {keys[index]: vectors[index] for index in missing}
            )

        # Every miss was filled above, so no None is left.
        filled = cast("list[np.ndarray]", vectors)
        return np.stack(filled).astype(np.float32, copy=False)