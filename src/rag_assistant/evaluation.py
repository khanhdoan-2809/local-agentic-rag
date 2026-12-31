from __future__ import annotations

import hashlib
import json
import unicodedata
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from .interfaces import Retriever
from .models import RetrievedChunk

UNANSWERABLE = "unanswerable"


def normalize_for_match(text: str) -> str:
    """Ignore case, line breaks and Unicode form when looking for a quote."""

    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def is_relevant(chunk: RetrievedChunk, evidence: dict[str, Any]) -> bool:
    """
    True when the chunk holds the labelled passage.

    With a quote, the page is only a note for humans: a chunk that crosses a
    page break knows just the page it starts on.
    """

    if chunk.source != evidence["source"]:
        return False

    if "quote" in evidence:
        return normalize_for_match(evidence["quote"]) in normalize_for_match(chunk.text)

    return evidence.get("page") in (None, chunk.page)


def evaluate_retrieval(
    retriever: Retriever,
    dataset_path: Path,
    top_k: int = 6,
    max_words: int | None = None,
) -> dict[str, Any]:
    """
    Does search find the passages that answer each question? No LLM needed.

    max_words also stops at a total text size, so runs with different chunk
    sizes can be compared on the same amount of context.
    """

    examples, dataset_hash = load_dataset(dataset_path)
    scored = [item for item in examples if item.get("type") != UNANSWERABLE]

    if not scored:
        raise ValueError("Evaluation file has no answerable questions")

    rows = [
        score_search(item, _within_budget(retriever.search(str(item["question"]))[:top_k], max_words))
        for item in scored
    ]

    return {
        "questions": len(rows),
        "skipped_unanswerable": len(examples) - len(rows),
        "top_k": top_k,
        "max_words": max_words,
        "dataset_hash": dataset_hash,
        f"hit_rate_at_{top_k}": _mean(row["hit"] for row in rows),
        "mrr": _mean(
            1.0 / row["first_relevant_rank"] if row["hit"] else 0.0 for row in rows
        ),
        f"recall_at_{top_k}": (
            sum(row["evidence_found"] for row in rows)
            / sum(row["evidence_total"] for row in rows)
        ),
        f"file_hit_rate_at_{top_k}": _mean(row["file_hit"] for row in rows),
        "mean_words": _mean(row["words"] for row in rows),
        "results": rows,
    }


def compare_reports(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """The change per metric, and the questions that flipped."""

    if before["dataset_hash"] != after["dataset_hash"]:
        raise ValueError("The runs used different questions, so their scores cannot be compared")

    for setting in ("top_k", "max_words"):
        if before[setting] != after[setting]:
            raise ValueError(f"The runs used a different {setting}")

    was_hit = {row["id"]: row["hit"] for row in before["results"]}
    is_hit = {row["id"]: row["hit"] for row in after["results"]}

    return {
        "metrics": {
            name: {
                "before": round(before[name], 4),
                "after": round(value, 4),
                "change": round(value - before[name], 4),
            }
            for name, value in after.items()
            if isinstance(value, float)
        },
        "newly_found": [key for key in is_hit if is_hit[key] and not was_hit[key]],
        "newly_missed": [key for key in is_hit if was_hit[key] and not is_hit[key]],
    }


def load_dataset(path: Path) -> tuple[list[dict[str, Any]], str]:
    """The golden questions, and a hash that changes whenever the file does."""

    raw = path.read_bytes()
    examples = json.loads(raw.decode("utf-8"))

    if not isinstance(examples, list) or not examples:
        raise ValueError("Evaluation file must contain a non-empty JSON array")

    return examples, hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()[:16]


def _mean(values: Iterable[float]) -> float:

    items = list(values)

    return sum(items) / len(items)


def _within_budget(
    results: list[RetrievedChunk],
    max_words: int | None
) -> list[RetrievedChunk]:
    """The top results that fit in max_words together."""

    if max_words is None:
        return results

    kept: list[RetrievedChunk] = []
    words = 0

    for chunk in results:
        words += len(chunk.text.split())

        if words > max_words:
            break

        kept.append(chunk)

    return kept


def score_search(item: dict[str, Any], results: list[RetrievedChunk]) -> dict[str, Any]:

    # Entries without labelled passages: any chunk of the file counts.
    any_of_files = [{"source": source} for source in item["expected_sources"]]
    evidence = item.get("evidence")

    first_rank = next(
        (
            rank
            for rank, chunk in enumerate(results, start=1)
            if any(is_relevant(chunk, passage) for passage in evidence or any_of_files)
        ),
        None,
    )

    hit = first_rank is not None

    return {
        "id": item.get("id", item["question"]),
        "question": item["question"],
        "type": item.get("type"),
        "hit": hit,
        "first_relevant_rank": first_rank,
        "evidence_found": (
            sum(any(is_relevant(chunk, passage) for chunk in results) for passage in evidence)
            if evidence
            else int(hit)
        ),
        "evidence_total": len(evidence) if evidence else 1,
        "file_hit": any(chunk.source in item["expected_sources"] for chunk in results),
        "words": sum(len(chunk.text.split()) for chunk in results),
        "retrieved": [f"{chunk.source}#p{chunk.page}" for chunk in results],
    }
