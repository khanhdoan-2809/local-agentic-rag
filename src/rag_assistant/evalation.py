from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .retrieval import HybridRetriever


def evaluate_retrieval(
    retriever: HybridRetriever,
    dataset_path: Path,
    top_k: int = 6
) -> dict[str, Any]:

    """
    Evaluate retrieval against expected source paths.
    No LLM judge is required.
    """

    examples = json.loads(
        dataset_path.read_text(
            encoding="utf-8"
        )
    )

    if (
        not isinstance(examples, list)
        or not examples
    ):

        raise ValueError(
            "Evaluation file must contain "
            "a non-empty JSON array"
        )

    hits = 0

    reciprocal_ranks: list[float] = []

    rows: list[dict[str, Any]] = []

    for item in examples:

        query = str(item["question"])

        expected = set(
            item["expected_sources"]
        )

        results = retriever.search(query)[:top_k]

        ranked_sources = [
            result.source
            for result in results
        ]

        first_relevant_rank = next(
            (
                index
                for index, source in enumerate(
                    ranked_sources,
                    start=1
                )
                if source in expected
            ),
            None,
        )

        hit = first_relevant_rank is not None

        hits += int(hit)

        reciprocal_ranks.append(
            1.0 / first_relevant_rank
            if hit
            else 0.0
        )

        rows.append(
            {
                "question": query,
                "hit": hit,
                "first_relevant_rank": first_relevant_rank,
                "retrieved_sources": ranked_sources,
            }
        )

    count = len(examples)

    return {
        "questions": count,

        f"hit_rate_at_{top_k}": (
            hits / count
        ),

        "mrr": (
            sum(reciprocal_ranks) / count
        ),

        "results": rows,
    }