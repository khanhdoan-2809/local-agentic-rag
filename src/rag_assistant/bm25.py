from __future__ import annotations

import math
from collections import Counter


class BM25Index:
    """
    Small, inspectable Okapi BM25 index
    for a local document collection.
    """

    def __init__(
        self,
        documents: list[list[str]],
        k1: float = 1.5,
        b: float = 0.75
    ) -> None:

        self.documents = documents
        self.k1 = k1
        self.b = b

        self.document_count = len(documents)

        self.document_lengths = [
            len(document)
            for document in documents
        ]

        self.average_length = (
            sum(self.document_lengths) / self.document_count
            if self.document_count
            else 0.0
        )

        # how often a word appears in each document
        self.term_frequencies = [
            Counter(document)
            for document in documents
        ]

        # how many documents contain it
        document_frequency: Counter[str] = Counter()
        for document in documents:
            document_frequency.update(set(document))

        # how much that word should weigh
        self.inverse_document_frequency = {
            term: math.log(
                1.0 + (
                        self.document_count - frequency + 0.5
                ) / (frequency + 0.5)
            )
            for term, frequency
            in document_frequency.items()
        }

    def get_scores(
            self,
            query_tokens: list[str]
    ) -> list[float]:

        if not self.document_count or not query_tokens:
            return [0.0] * self.document_count

        scores: list[float] = []

        for index, frequencies in enumerate(self.term_frequencies):

            document_length = self.document_lengths[index]

            length_norm = (
                self.k1 * (
                        1.0 - self.b
                        + self.b * document_length / self.average_length
                )
                if self.average_length
                else 0.0
            )

            score = 0.0

            for term in query_tokens:

                frequency = frequencies.get(term, 0)
                if not frequency:
                    continue

                idf = self.inverse_document_frequency.get(
                    term,
                    0.0
                )

                score += (
                        idf
                        * (frequency * (self.k1 + 1.0))
                        / (frequency + length_norm)
                )

            scores.append(score)

        return scores