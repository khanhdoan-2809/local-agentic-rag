from __future__ import annotations

import os

import numpy as np


class LocalEmbedder:
    """Lazy-loaded SentenceTransformer embedding provider running on CPU."""

    def __init__(
        self,
        model_name: str,
        expected_dimension: int,
        batch_size: int = 32,
        num_threads: int = 0,
    ) -> None:

        self.model_name = model_name
        self.expected_dimension = expected_dimension
        self.batch_size = batch_size
        # 0 = every logical core. Torch defaults to physical cores only,
        # which measured ~1.6x slower for bge-m3 on an 8-core/16-thread CPU.
        self.num_threads = num_threads or os.cpu_count() or 1
        self._model = None

    def _load_model(self):

        if self._model is None:

            import torch
            from sentence_transformers import SentenceTransformer

            # Process-wide setting: the reranker shares these threads.
            torch.set_num_threads(self.num_threads)

            self._model = SentenceTransformer(
                self.model_name,
                device="cpu"
            )

            actual_dimension = (
                self._model.get_embedding_dimension()
            )

            if actual_dimension != self.expected_dimension:

                raise ValueError(
                    f"Embedding model {self.model_name!r} "
                    f"returns {actual_dimension} dimensions, "
                    f"but EMBEDDING_DIMENSION is "
                    f"{self.expected_dimension}. Update your .env."
                )

        return self._model

    def embed(self, texts: list[str]) -> np.ndarray:

        if not texts:

            return np.empty(
                (0, self.expected_dimension),
                dtype=np.float32
            )

        if any(not text.strip() for text in texts):

            raise ValueError(
                "Embedding input cannot contain empty strings"
            )

        model = self._load_model()

        vectors = model.encode(
            texts,
            batch_size=self.batch_size,
            show_progress_bar=False,
            convert_to_numpy=True,
            normalize_embeddings=True,
        )

        vectors = np.asarray(
            vectors,
            dtype=np.float32
        )

        if (
            vectors.ndim != 2
            or vectors.shape != (
                len(texts),
                self.expected_dimension
            )
        ):

            raise ValueError(
                f"Unexpected embedding shape {vectors.shape}; "
                f"expected ({len(texts)}, "
                f"{self.expected_dimension})"
            )

        if not np.isfinite(vectors).all():

            raise ValueError(
                "Embedding model returned NaN or infinite values"
            )

        return vectors