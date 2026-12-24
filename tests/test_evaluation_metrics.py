from __future__ import annotations

import json
import unicodedata

import pytest

from rag_assistant.evaluation import compare_reports, evaluate_retrieval, is_relevant
from rag_assistant.models import RetrievedChunk


def _chunk(text: str, source: str = "a.pdf", page: int = 1) -> RetrievedChunk:
    return RetrievedChunk(chunk_id=f"{source}-{page}-{text}", text=text, source=source, page=page, score=1.0)


class _Retriever:
    """Returns fixed results per question."""

    chunk_count = 1
    index_version = "test"

    def __init__(self, results: dict[str, list[RetrievedChunk]]) -> None:
        self.results = results

    def search(self, query: str) -> list[RetrievedChunk]:
        return self.results[query]


def _dataset(tmp_path, items):
    path = tmp_path / "questions.json"
    path.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    return path


def _item(question: str, *quotes: str, **extra):
    return {
        "id": question,
        "question": question,
        "expected_sources": ["a.pdf"],
        "evidence": [{"source": "a.pdf", "page": 1, "quote": quote} for quote in quotes],
        **extra,
    }


# ---------- Relevance ----------


def test_quote_matches_across_line_breaks_case_and_unicode_form():
    evidence = {"source": "a.pdf", "page": 1, "quote": "Đủ 18 tuổi"}

    assert is_relevant(_chunk(unicodedata.normalize("NFD", "từ đủ\n 18 tuổi trở lên")), evidence)


def test_right_file_but_wrong_passage_is_not_relevant():
    evidence = {"source": "a.pdf", "page": 1, "quote": "18 tuổi"}

    assert not is_relevant(_chunk("vàng miếng"), evidence)
    assert not is_relevant(_chunk("18 tuổi", source="b.pdf"), evidence)


def test_quote_decides_even_when_the_chunk_starts_on_an_earlier_page():
    # A chunk that crosses a page break only knows the page it starts on.
    assert is_relevant(_chunk("18 tuổi", page=1), {"source": "a.pdf", "page": 2, "quote": "18 tuổi"})


def test_without_a_quote_the_page_or_file_decides():
    assert is_relevant(_chunk("x", page=2), {"source": "a.pdf", "page": 2})
    assert not is_relevant(_chunk("x", page=1), {"source": "a.pdf", "page": 2})
    assert is_relevant(_chunk("x", page=1), {"source": "a.pdf"})


# ---------- Metrics ----------


def test_metrics(tmp_path):
    dataset = _dataset(
        tmp_path,
        [
            _item("second", "beta"),  # found at rank 2
            _item("half", "alpha", "gamma"),  # one of two passages found
            _item("missed", "delta"),  # right file, wrong passages
        ],
    )
    found = [_chunk("alpha"), _chunk("beta")]

    report = evaluate_retrieval(
        _Retriever({"second": found, "half": found, "missed": found}), dataset, top_k=6
    )

    assert report["hit_rate_at_6"] == pytest.approx(2 / 3)
    assert report["mrr"] == pytest.approx((1 / 2 + 1 + 0) / 3)
    assert report["recall_at_6"] == pytest.approx(2 / 4)  # passages, not questions
    assert report["file_hit_rate_at_6"] == 1.0  # what the old labels would have said


def test_unanswerable_questions_are_not_scored(tmp_path):
    dataset = _dataset(
        tmp_path, [_item("q", "alpha"), _item("none", type="unanswerable")]
    )

    report = evaluate_retrieval(_Retriever({"q": [_chunk("alpha")]}), dataset)

    assert report["questions"] == 1
    assert report["skipped_unanswerable"] == 1
    assert report["hit_rate_at_6"] == 1.0


def test_word_budget_cuts_the_results(tmp_path):
    # Bigger chunks must not win just because top-k of them holds more text.
    dataset = _dataset(tmp_path, [_item("q", "target")])
    results = [_chunk("one two three"), _chunk("four five target")]

    def hit(max_words):
        return evaluate_retrieval(_Retriever({"q": results}), dataset, max_words=max_words)[
            "hit_rate_at_6"
        ]

    assert hit(6) == 1.0
    assert hit(5) == 0.0


@pytest.mark.parametrize("items", [[], {}, [{"id": "n", "question": "n", "type": "unanswerable"}]])
def test_a_dataset_with_nothing_to_score_is_rejected(tmp_path, items):
    with pytest.raises(ValueError):
        evaluate_retrieval(_Retriever({}), _dataset(tmp_path, items))


# ---------- Comparing runs ----------


def _report(tmp_path, text, items=None):
    dataset = _dataset(tmp_path, items or [_item("q", "alpha")])
    return evaluate_retrieval(_Retriever({"q": [_chunk(text)]}), dataset)


def test_compare_shows_changes_and_flipped_questions(tmp_path):
    diff = compare_reports(_report(tmp_path, "alpha"), _report(tmp_path, "other"))

    assert diff["metrics"]["hit_rate_at_6"] == {"before": 1.0, "after": 0.0, "change": -1.0}
    assert diff["newly_missed"] == ["q"]
    assert diff["newly_found"] == []


def test_compare_refuses_runs_that_cannot_be_compared(tmp_path):
    before = _report(tmp_path, "alpha")

    with pytest.raises(ValueError, match="different questions"):
        compare_reports(before, _report(tmp_path, "alpha", [_item("q", "beta")]))

    with pytest.raises(ValueError, match="top_k"):
        compare_reports(before, {**before, "top_k": 3})
