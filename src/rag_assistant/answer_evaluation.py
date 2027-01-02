"""Ask the agent the golden questions and score its answers, without an LLM judge."""

from __future__ import annotations

import math
import re
import time
from collections import Counter
from collections.abc import Callable, Collection, Sequence
from pathlib import Path
from typing import Any

from .agent.prompts import (
    EMPTY_INDEX_MESSAGE,
    NO_RESPONSE_MESSAGE,
    NO_VALID_CITATION_MESSAGE,
    NOT_FOUND_MESSAGE,
)
from .evaluation import (
    UNANSWERABLE,
    is_relevant,
    load_dataset,
    normalize_for_match,
    score_search,
)
from .models import AgentResult, Conversation, RetrievedChunk, Turn

ANSWERED = "answered"
NOT_FOUND = "not_found"
ASKED_BACK = "asked_back"
ERROR = "error"

# Every fixed reply of the agent. Any other text is the model's own answer.
OUTCOMES = {
    NOT_FOUND_MESSAGE: NOT_FOUND,
    NO_VALID_CITATION_MESSAGE: "no_valid_citation",
    NO_RESPONSE_MESSAGE: "no_response",
    EMPTY_INDEX_MESSAGE: "empty_index",
}


def _simplify_numbers(text: str) -> str:
    """The laws write "05%" and "10 (mười) ngày"; a model may write "5 %" and "10 ngày"."""

    text = normalize_for_match(text.replace("*", ""))  # "**5** %": Markdown bold
    text = re.sub(r"(?<=\d)\s*\([^\d)]+\)", "", text)
    text = re.sub(r"(?<![\d.,])0+(?=\d)", "", text)

    return re.sub(r"\s*(?:%|phần trăm)", "%", text)


def has_fact(answer: str, fact: str | list[str]) -> bool:
    """True when the answer states the fact. A list holds the accepted spellings."""

    text = _simplify_numbers(answer)
    spellings = [fact] if isinstance(fact, str) else fact

    return any(
        re.search(
            rf"(?<!\w)(?<!\d[.,]){re.escape(_simplify_numbers(spelling))}(?!\w)", text
        )
        for spelling in spellings
    )


def score_answer(item: dict[str, Any], result: AgentResult) -> dict[str, Any]:
    """One row of the report: what the answer got right, and whether it passed."""

    # The golden questions are complete, so asking back is a failure.
    outcome = ASKED_BACK if result.awaiting_reply else OUTCOMES.get(result.answer, ANSWERED)
    evidence = item.get("evidence", [])
    facts = item.get("must_include", [])

    missing = [fact for fact in facts if not has_fact(result.answer, fact)]
    passages_cited = sum(
        any(is_relevant(chunk, passage) for chunk in result.sources) for passage in evidence
    )

    if item.get("type") == UNANSWERABLE:
        passed = outcome == NOT_FOUND
    else:
        passed = outcome == ANSWERED and not missing and passages_cited > 0

    return {
        "id": item["id"],
        "type": item.get("type"),
        "outcome": outcome,
        "passed": passed,
        "facts_total": len(facts),
        "facts_missing": missing,
        "passages_total": len(evidence),
        "passages_cited": passages_cited,
        "citations": len(result.sources),
        "citations_relevant": sum(
            any(is_relevant(chunk, passage) for passage in evidence) for chunk in result.sources
        ),
        "searches": sum(item.action == "search_documents" for item in result.activities),
        "answer": result.answer,
    }


def diagnose(row: dict[str, Any], first_search: dict[str, Any] | None) -> str:
    """Which part to look at. `first_search` is None when there is no passage to find."""

    if row["outcome"] == ERROR:
        return ERROR

    if row["passed"]:
        found_later = first_search is not None and not first_search["hit"]
        return "later_search" if found_later else "ok"

    missed = (
        first_search is not None
        and first_search["evidence_found"] < first_search["evidence_total"]
        # Cited all the same: a later search found it.
        and row["passages_cited"] < row["passages_total"]
    )

    return "retrieval" if missed else "generation"


class NoHistory:
    """A chat store that keeps nothing, so no question sees an earlier one."""

    def get(self, session_id: str) -> list[dict[str, str]]:
        return []

    def turns(self, session_id: str) -> list[Turn]:
        return []

    def append_turn(
        self,
        session_id: str,
        user: str,
        assistant: str,
        sources: Sequence[RetrievedChunk] = (),
        only_existing: bool = False,
    ) -> None:
        pass

    def delete(self, session_id: str) -> bool:
        return False

    def list_sessions(self, client: str, limit: int = 50) -> list[Conversation]:
        return []


class NoPauses:
    """Lets the agent ask back, and forgets the question."""

    def load(self, session_id: str) -> bytes | None:
        return None

    def save(self, session_id: str, state: bytes) -> None:
        pass

    def delete(self, session_id: str, state: bytes) -> None:
        pass

    def discard(self, session_id: str) -> bool:
        return False


def evaluate_answers(
    ask: Callable[[str], AgentResult],
    dataset_path: Path,
    repeats: int = 1,
    ids: Collection[str] = (),
    on_row: Callable[[dict[str, Any]], None] | None = None,
    search: Callable[[str], list[RetrievedChunk]] | None = None,
) -> dict[str, Any]:
    """
    Ask every golden question (or only `ids`) and sum up the scores.

    `ask` must use no answer cache and no chat history: a cached answer would
    be graded again instead of a new one. With `search`, the agent's own search,
    each row also says whether search or the model failed.
    """

    examples, dataset_hash = load_dataset(dataset_path)

    if unknown := set(ids) - {item["id"] for item in examples}:
        raise ValueError(f"No such question: {', '.join(sorted(unknown))}")

    asked = [item for item in examples if not ids or item["id"] in ids]
    first_searches = {
        item["id"]: score_search(item, search(str(item["question"])))
        for item in asked
        if search is not None and item.get("type") != UNANSWERABLE
    }
    rows: list[dict[str, Any]] = []

    for _ in range(repeats):
        for item in asked:
            row = _ask_and_score(ask, item)

            if search is not None:
                row["diagnosis"] = diagnose(row, first_searches.get(item["id"]))

            rows.append(row)

            if on_row is not None:
                on_row(rows[-1])

    return {
        "dataset_hash": dataset_hash,
        "repeats": repeats,
        **summarize(rows),
        "results": rows,
    }


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The totals over all rows. A rate is None when there is nothing to divide by."""

    answerable = [row for row in rows if row["type"] != UNANSWERABLE]
    unanswerable = [row for row in rows if row["type"] == UNANSWERABLE]
    seconds = sorted(row["seconds"] for row in rows)
    passed_by_id: dict[str, set[bool]] = {}

    for row in rows:
        passed_by_id.setdefault(row["id"], set()).add(row["passed"])

    def total(name: str) -> int:
        return sum(row[name] for row in answerable)

    return {
        "answers": len(rows),
        "passed": sum(row["passed"] for row in rows),
        "by_type": {
            kind: {
                "answers": count,
                "passed": sum(row["passed"] for row in rows if row["type"] == kind),
            }
            for kind, count in Counter(row["type"] for row in rows).items()
        },
        "outcomes": dict(Counter(row["outcome"] for row in rows)),
        "diagnoses": dict(Counter(row["diagnosis"] for row in rows if "diagnosis" in row)),
        "pass_rate": _rate(sum(row["passed"] for row in rows), len(rows)),
        "answer_rate": _rate(
            sum(row["outcome"] == ANSWERED for row in answerable), len(answerable)
        ),
        "correct_abstention": _rate(
            sum(row["passed"] for row in unanswerable), len(unanswerable)
        ),
        "facts_found": _rate(
            total("facts_total") - sum(len(row["facts_missing"]) for row in answerable),
            total("facts_total"),
        ),
        "citation_precision": _rate(total("citations_relevant"), total("citations")),
        "citation_recall": _rate(total("passages_cited"), total("passages_total")),
        "mean_searches": _rate(sum(row["searches"] for row in rows), len(rows)),
        "seconds_p50": _percentile(seconds, 0.50),
        "seconds_p95": _percentile(seconds, 0.95),
        # Passed with no fact to check, so only the citation was right: read these.
        "passed_on_citation_only": sorted(
            {row["id"] for row in answerable if row["passed"] and not row["facts_total"]}
        ),
        # Passed in some repeats and failed in others.
        "flaky": sorted(key for key, results in passed_by_id.items() if len(results) > 1),
    }


def check_comparable(
    before: dict[str, Any], dataset_path: Path, ids: Collection[str] = ()
) -> None:
    """ValueError when a run of these questions can't be compared with the report `before`."""

    if not all("passed" in row for row in before.get("results", [{}])):
        raise ValueError("This is not a report of tools/evaluate_answers.py")

    examples, dataset_hash = load_dataset(dataset_path)

    if before["dataset_hash"] != dataset_hash:
        raise ValueError("The report used different questions, so its scores cannot be compared")

    asked = {item["id"] for item in examples if not ids or item["id"] in ids}

    if {row["id"] for row in before["results"]} != asked:
        raise ValueError("One of the runs asked only some of the questions")


def compare_answer_reports(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """The settings and scores that changed, and the questions that did better or worse.

    Only for reports of the same questions: see check_comparable().
    """

    was, now = _pass_shares(before["results"]), _pass_shares(after["results"])
    old, new = _conditions(before), _conditions(after)

    return {
        "changed_settings": {
            name: {"before": old.get(name), "after": new.get(name)}
            for name in dict.fromkeys((*old, *new))
            if old.get(name) != new.get(name)
        },
        "metrics": {
            name: {
                "before": before[name],
                "after": value,
                "change": round(value - before[name], 4),
            }
            for name, value in after.items()
            if isinstance(value, float) and isinstance(before.get(name), float)
        },
        # Not rates: failed calls must not look like worse answers.
        "counts": {
            name: {"before": before.get(name), "after": after[name]}
            for name in ("outcomes", "diagnoses")
        },
        "better": {
            key: {"before": was[key], "after": now[key]} for key in now if now[key] > was[key]
        },
        "worse": {
            key: {"before": was[key], "after": now[key]} for key in now if now[key] < was[key]
        },
    }


def _conditions(report: dict[str, Any]) -> dict[str, Any]:
    """What produced the scores."""

    names = ("prompt_hash", "index_version", "repeats")

    return {**report.get("settings", {}), **{name: report.get(name) for name in names}}


def _pass_shares(rows: list[dict[str, Any]]) -> dict[str, float]:
    """Question ID -> the share of its repeats that passed."""

    passes: dict[str, list[bool]] = {}

    for row in rows:
        passes.setdefault(row["id"], []).append(row["passed"])

    return {key: round(sum(results) / len(results), 4) for key, results in passes.items()}


def _ask_and_score(ask: Callable[[str], AgentResult], item: dict[str, Any]) -> dict[str, Any]:

    started = time.perf_counter()

    try:
        row = score_answer(item, ask(str(item["question"])))
    except Exception as exc:  # one failed call must not lose a run of an hour
        row = {
            **score_answer(item, AgentResult(answer="", session_id="")),
            "outcome": ERROR,
            "passed": False,
            "error": f"{type(exc).__name__}: {exc}",
        }

    return {**row, "seconds": round(time.perf_counter() - started, 1)}


def _rate(part: float, whole: int) -> float | None:

    return round(part / whole, 4) if whole else None


def _percentile(ordered: list[float], share: float) -> float | None:
    """Nearest rank: a time that was really measured, not one in between."""

    return ordered[math.ceil(share * len(ordered)) - 1] if ordered else None
