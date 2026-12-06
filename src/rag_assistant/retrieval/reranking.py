from __future__ import annotations

from ..models import RetrievedChunk


class CrossEncoderReranker:
    """
    Lazy-loaded cross-encoder.

    It scores query/passage pairs jointly.
    """

    def __init__(self, model_name: str) -> None:
        self.model_name = model_name
        self._model = None

    def _load_model(self):
        if self._model is None:
            from sentence_transformers import CrossEncoder
            self._model = CrossEncoder(self.model_name, device="cpu")

        return self._model

    def rerank(
            self,
            query: str,
            candidates: list[RetrievedChunk]
    ) -> list[RetrievedChunk]:

        if not candidates:
            return[]

        pairs = [
            (query, item.text)
            for item in candidates
        ]

        scores = self._load_model().predict(
            pairs,
            batch_size=16,
            show_progress_bar=False,
            convert_to_numpy=True
        )

        ranked = [
            RetrievedChunk(
                chunk_id=item.chunk_id,
                text=item.text,
                source=item.source,
                page=item.page,
                title=item.title,
                score=float(score),
            )
            for item, score in zip(
                candidates,
                scores,
                strict=True
            )
        ]

        return sorted(ranked, key=lambda item: item.score, reverse=True)