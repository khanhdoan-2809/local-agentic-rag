"""Score one answer of the agent against its golden question. No LLM needed."""

from __future__ import annotations

import re
from typing import Any

from .agent.prompts import (
    EMPTY_INDEX_MESSAGE,
    NO_RESPONSE_MESSAGE,
    NO_VALID_CITATION_MESSAGE,
    NOT_FOUND_MESSAGE,
)
from .evaluation import UNANSWERABLE, is_relevant, normalize_for_match
from .models import AgentResult

ANSWERED = "answered"
NOT_FOUND = "not_found"

# Every fixed reply of the agent. Any other text is the model's own answer.
OUTCOMES = {
    NOT_FOUND_MESSAGE: NOT_FOUND,
    NO_VALID_CITATION_MESSAGE: "no_valid_citation",
    NO_RESPONSE_MESSAGE: "no_response",
    EMPTY_INDEX_MESSAGE: "empty_index",
}


def _simplify_numbers(text: str) -> str:
    """The laws write "05%" and "10 (mười) ngày"; a model may write "5 %" and "10 ngày"."""

    text = normalize_for_match(text)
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

    outcome = OUTCOMES.get(result.answer, ANSWERED)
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
