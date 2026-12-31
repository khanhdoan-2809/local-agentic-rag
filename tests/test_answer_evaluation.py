from __future__ import annotations

import json

import pytest
from fakes import (
    FakeMemory,
    FakeRetriever,
    ScriptedLLM,
    answer,
    cite_first_evidence,
    make_settings,
    search_call,
)

from rag_assistant.agent import AgenticRAG
from rag_assistant.agent.prompts import (
    FALLBACK_MESSAGES,
    NO_VALID_CITATION_MESSAGE,
    NOT_FOUND_MESSAGE,
)
from rag_assistant.answer_evaluation import (
    OUTCOMES,
    NoHistory,
    check_comparable,
    compare_answer_reports,
    evaluate_answers,
    has_fact,
    score_answer,
    summarize,
)
from rag_assistant.models import AgentResult, RetrievedChunk


def _chunk(chunk_id: str, text: str) -> RetrievedChunk:
    return RetrievedChunk(chunk_id=chunk_id * 24, text=text, source="law.pdf", page=47, score=1.0)


PERSON = _chunk("a", "1. Một cổ đông là cá nhân không được sở hữu cổ phần vượt quá 05% vốn điều lệ.")
RELATED = _chunk("b", "3. Cổ đông và người có liên quan không được sở hữu vượt quá 15% vốn điều lệ.")
OTHER = _chunk("c", "Ban kiểm soát của ngân hàng thương mại có tối thiểu 05 thành viên.")


def _item(*quotes: str, facts: tuple = (), kind: str = "single_fact") -> dict:
    return {
        "id": "q",
        "type": kind,
        "question": "Một người được nắm giữ bao nhiêu phần trăm cổ phần?",
        "expected_sources": ["law.pdf"],
        "evidence": [{"source": "law.pdf", "page": 47, "quote": quote} for quote in quotes],
        "must_include": list(facts),
    }


def _result(text: str, *sources: RetrievedChunk) -> AgentResult:
    return AgentResult(answer=text, session_id="s", sources=list(sources))


# ---------- Key facts ----------


@pytest.mark.parametrize(
    ("text", "fact"),
    [
        ("không vượt quá 5% vốn điều lệ", "5%"),
        ("không vượt quá 05% vốn điều lệ", "5%"),
        ("không vượt quá 5 % vốn điều lệ", "5%"),
        ("không vượt quá 5 phần trăm vốn điều lệ", "5%"),
        ("không vượt quá **5%**.", "5%"),
        ("chậm nhất **10** ngày", "10 ngày"),
        ("gồm 5%,10%", "10%"),
        ("lãi suất 0%/năm", "0%"),
        ("trong 10 (mười) ngày", "10 ngày"),
        ("tối đa 05 (năm) năm", "5 năm"),
        ("cho vay Trung\nhạn", "trung hạn"),
    ],
)
def test_a_fact_is_found_however_the_number_is_written(text, fact):
    assert has_fact(text, fact)


@pytest.mark.parametrize(
    ("text", "fact"),
    [
        ("không vượt quá 15% vốn điều lệ", "5%"),
        ("không vượt quá 0,5%", "5%"),
        ("không vượt quá 1.5%", "5%"),
        ("lãi suất 10%/năm", "0%"),
        ("trong 110 ngày", "10 ngày"),
        ("phí 10.000 đồng", "0 đồng"),
        ("không vượt quá 1,05%", "1,5%"),
        ("theo Điều 63", "Điều 6"),
    ],
)
def test_a_fact_is_not_found_inside_another_number(text, fact):
    assert not has_fact(text, fact)


@pytest.mark.parametrize("text", ["từ ngày 01 tháng 7 năm 2024", "từ ngày 01/07/2024"])
def test_a_list_holds_the_accepted_spellings_of_one_fact(text):
    assert has_fact(text, ["1 tháng 7 năm 2024", "1/7/2024"])
    assert not has_fact("từ ngày 01/08/2024", ["1 tháng 7 năm 2024", "1/7/2024"])


# ---------- One row ----------


def test_an_answer_with_the_fact_and_the_right_passage_passes():
    row = score_answer(_item("là cá nhân", facts=("5%",)), _result("Tối đa 5%.", PERSON, OTHER))

    assert row["passed"]
    assert row["outcome"] == "answered"
    assert (row["passages_cited"], row["passages_total"]) == (1, 1)
    assert (row["citations_relevant"], row["citations"]) == (1, 2)


def test_a_wrong_number_fails_even_with_the_right_passage():
    row = score_answer(_item("là cá nhân", facts=("5%",)), _result("Tối đa 15%.", PERSON))

    assert not row["passed"]
    assert row["facts_missing"] == ["5%"]


def test_the_right_number_from_the_wrong_passage_fails():
    row = score_answer(_item("là cá nhân", facts=("5%",)), _result("Tối đa 5%.", OTHER))

    assert not row["passed"]
    assert row["passages_cited"] == 0


def test_a_half_answered_question_fails_and_shows_what_is_missing():
    item = _item("là cá nhân", "người có liên quan", facts=("5%", "15%"), kind="multi_part")

    row = score_answer(item, _result("Cá nhân: tối đa 5%.", PERSON))

    assert not row["passed"]
    assert (row["facts_missing"], row["facts_total"]) == (["15%"], 2)
    assert (row["passages_cited"], row["passages_total"]) == (1, 2)


def test_not_found_is_right_only_when_the_documents_have_no_answer():
    refusal = _result(NOT_FOUND_MESSAGE)

    assert score_answer(_item(kind="unanswerable"), refusal)["passed"]
    assert not score_answer(_item("là cá nhân"), refusal)["passed"]


@pytest.mark.parametrize("text", ["Phí là 1.100 đồng.", NO_VALID_CITATION_MESSAGE])
def test_an_unanswerable_question_needs_exactly_the_not_found_message(text):
    assert not score_answer(_item(kind="unanswerable"), _result(text, OTHER))["passed"]


def test_asking_back_is_not_an_answer():
    asked = AgentResult(answer="Bạn là cá nhân, tối đa 5%?", session_id="s", awaiting_reply=True)

    row = score_answer(_item("là cá nhân", facts=("5%",)), asked)

    assert (row["outcome"], row["passed"]) == ("asked_back", False)


def test_every_fixed_reply_has_an_outcome():
    # One missing here would be counted as an answer.
    assert set(OUTCOMES) == set(FALLBACK_MESSAGES)


# ---------- With the real agent ----------


def _run(tmp_path, *replies) -> AgentResult:
    agent = AgenticRAG(
        settings=make_settings(tmp_path),
        retriever=FakeRetriever([PERSON]),
        llm=ScriptedLLM(list(replies)),
        memory=FakeMemory(),
    )
    return agent.run(_item()["question"])


def test_the_row_counts_the_searches_and_citations_of_the_agent(tmp_path):
    result = _run(
        tmp_path,
        search_call(_item()["question"]),  # a repeat: the agent skips it
        search_call("tỷ lệ sở hữu"),
        cite_first_evidence("Tối đa 5% [[{chunk_id}]]."),
    )

    row = score_answer(_item("là cá nhân", facts=("5%",)), result)

    assert row["passed"]
    assert len(result.activities) == 3
    assert (row["searches"], row["citations_relevant"]) == (2, 1)


def test_a_made_up_citation_is_its_own_outcome(tmp_path):
    result = _run(tmp_path, answer(f"Tối đa 5% [[{'f' * 24}]]."))

    row = score_answer(_item("là cá nhân", facts=("5%",)), result)

    assert (row["outcome"], row["passed"]) == ("no_valid_citation", False)


def test_without_history_a_question_does_not_see_the_one_before(tmp_path):
    llm = ScriptedLLM([cite_first_evidence("5% [[{chunk_id}]].")] * 2)
    agent = AgenticRAG(
        settings=make_settings(tmp_path),
        retriever=FakeRetriever([PERSON]),
        llm=llm,
        memory=NoHistory(),
    )

    agent.run("Câu hỏi một?", session_id="same")
    agent.run("Câu hỏi hai?", session_id="same")

    assert len(llm.calls[0]["messages"]) == len(llm.calls[1]["messages"])
    assert "Câu hỏi một?" not in json.dumps(llm.calls[1]["messages"], ensure_ascii=False)


# ---------- All questions ----------


def _dataset(tmp_path):
    items = [
        {**_item("là cá nhân", facts=("5%",)), "id": "person"},
        {
            **_item("là cá nhân", "người có liên quan", facts=("5%", "15%"), kind="multi_part"),
            "id": "both",
        },
        {**_item("là cá nhân"), "id": "no-fact"},
        {**_item(kind="unanswerable"), "id": "none-a"},
        {**_item(kind="unanswerable"), "id": "none-b"},
    ]
    path = tmp_path / "questions.json"
    path.write_text(
        json.dumps([{**item, "question": item["id"]} for item in items]), encoding="utf-8"
    )
    return path


ANSWERS = {
    "person": _result("Tối đa 5%.", PERSON, OTHER),
    "both": _result("Cá nhân: tối đa 5%.", PERSON),
    "no-fact": _result("Không rõ.", PERSON),
    "none-a": _result(NOT_FOUND_MESSAGE),
    "none-b": _result("Phí là 1.100 đồng.", OTHER),
}


def test_the_totals(tmp_path):
    report = evaluate_answers(ANSWERS.__getitem__, _dataset(tmp_path))

    assert (report["answers"], report["passed"], report["pass_rate"]) == (5, 3, 0.6)
    assert report["by_type"] == {
        "single_fact": {"answers": 2, "passed": 2},
        "multi_part": {"answers": 1, "passed": 0},
        "unanswerable": {"answers": 2, "passed": 1},
    }
    assert report["outcomes"] == {"answered": 4, "not_found": 1}
    assert report["answer_rate"] == 1.0
    assert report["correct_abstention"] == 0.5
    assert report["facts_found"] == 0.6667  # 2 of 3
    # The citation of the wrong answer to "none-b" is not counted here.
    assert report["citation_precision"] == 0.75  # 3 of 4
    assert report["citation_recall"] == 0.75  # 3 of 4
    assert report["passed_on_citation_only"] == ["no-fact"]
    assert report["flaky"] == []


def test_repeats_show_the_questions_that_sometimes_fail(tmp_path):
    texts = iter(["Tối đa 5%.", "Tối đa 15%."])

    report = evaluate_answers(
        lambda question: _result(next(texts), PERSON),
        _dataset(tmp_path),
        repeats=2,
        ids=["person"],
    )

    assert (report["answers"], report["passed"]) == (2, 1)
    assert report["flaky"] == ["person"]


def test_a_failed_call_is_a_failed_row_and_the_run_goes_on(tmp_path):
    def ask(question: str) -> AgentResult:
        if question in ("person", "none-a"):
            raise TimeoutError("LLM call took longer than 120 s")
        return ANSWERS[question]

    seen = []
    report = evaluate_answers(ask, _dataset(tmp_path), on_row=seen.append)

    assert report["outcomes"] == {"error": 2, "answered": 3}
    assert report["passed"] == 1
    assert report["answer_rate"] == 0.6667
    assert report["correct_abstention"] == 0.0
    assert report["results"][0]["error"] == "TimeoutError: LLM call took longer than 120 s"
    assert seen == report["results"]


def test_an_unknown_question_id_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="nope"):
        evaluate_answers(ANSWERS.__getitem__, _dataset(tmp_path), ids=["person", "nope"])


def test_a_rate_with_nothing_to_count_is_none_not_zero(tmp_path):
    report = evaluate_answers(ANSWERS.__getitem__, _dataset(tmp_path), ids=["none-a"])

    assert report["correct_abstention"] == 1.0
    assert (report["answer_rate"], report["facts_found"]) == (None, None)


def test_the_percentiles_are_measured_times():
    row = score_answer(_item("là cá nhân"), _result("Tối đa 5%.", PERSON))

    report = summarize([{**row, "seconds": float(n)} for n in range(20, 0, -1)])

    assert (report["seconds_p50"], report["seconds_p95"]) == (10.0, 19.0)


# ---------- Search or the model? ----------


def test_each_failure_says_whether_search_or_the_model_failed(tmp_path):
    found = {
        "person": [PERSON],
        "both": [PERSON],  # one of its two passages
        "no-fact": [OTHER],  # passes: a later search found it
    }
    answers = {**ANSWERS, "person": _result("Tối đa 7%.", PERSON)}

    report = evaluate_answers(
        answers.__getitem__, _dataset(tmp_path), search=found.__getitem__
    )

    assert {row["id"]: row["diagnosis"] for row in report["results"]} == {
        "person": "generation",
        "both": "retrieval",
        "no-fact": "later_search",
        "none-a": "ok",
        "none-b": "generation",
    }
    assert report["diagnoses"] == {
        "generation": 2,
        "retrieval": 1,
        "later_search": 1,
        "ok": 1,
    }


def test_search_is_not_blamed_when_a_later_search_found_the_passage(tmp_path):
    report = evaluate_answers(
        lambda _: _result("Tối đa 7%.", PERSON),
        _dataset(tmp_path),
        ids=["person"],
        search=lambda _: [OTHER],
    )

    assert report["results"][0]["diagnosis"] == "generation"


def test_a_failed_call_is_not_blamed_on_search_or_the_model(tmp_path):
    def ask(question: str) -> AgentResult:
        raise TimeoutError

    report = evaluate_answers(ask, _dataset(tmp_path), ids=["person"], search=lambda _: [])

    assert report["diagnoses"] == {"error": 1}


# ---------- Two runs ----------


def _report(tmp_path, answers: dict, ids=(), **conditions) -> dict:
    report = evaluate_answers(answers.__getitem__, _dataset(tmp_path), ids=ids)

    return {**report, "settings": {"chat_model": "a"}, "prompt_hash": "p1", **conditions}


def test_a_comparison_names_the_questions_and_settings_that_changed(tmp_path):
    before = _report(tmp_path, ANSWERS)
    after = _report(
        tmp_path,
        {
            **ANSWERS,
            "person": _result("Tối đa 7%.", PERSON),
            "none-b": _result(NOT_FOUND_MESSAGE),
        },
        prompt_hash="p2",
    )

    changes = compare_answer_reports(before, after)

    assert changes["changed_settings"] == {"prompt_hash": {"before": "p1", "after": "p2"}}
    assert changes["better"] == {"none-b": {"before": 0.0, "after": 1.0}}
    assert changes["worse"] == {"person": {"before": 1.0, "after": 0.0}}
    assert changes["metrics"]["correct_abstention"] == {
        "before": 0.5,
        "after": 1.0,
        "change": 0.5,
    }
    # The total hides both changes.
    assert changes["metrics"]["pass_rate"]["change"] == 0.0


def test_a_question_that_passes_less_often_is_worse(tmp_path):
    before = _report(tmp_path, ANSWERS, ids=["person"])
    texts = iter(["Tối đa 5%.", "Tối đa 15%."])
    after = evaluate_answers(
        lambda _: _result(next(texts), PERSON), _dataset(tmp_path), repeats=2, ids=["person"]
    )

    assert compare_answer_reports(before, after)["worse"] == {
        "person": {"before": 1.0, "after": 0.5}
    }


def test_failed_calls_are_shown_and_not_only_as_worse_answers(tmp_path):
    def timeout(_question: str) -> AgentResult:
        raise TimeoutError

    before = _report(tmp_path, ANSWERS, ids=["person"])
    after = evaluate_answers(timeout, _dataset(tmp_path), ids=["person"])

    counts = compare_answer_reports(before, after)["counts"]

    assert counts["outcomes"] == {"before": {"answered": 1}, "after": {"error": 1}}


def test_runs_of_different_questions_are_not_compared(tmp_path):
    report, dataset = _report(tmp_path, ANSWERS), _dataset(tmp_path)

    check_comparable(report, dataset)
    check_comparable(_report(tmp_path, ANSWERS, ids=["person"]), dataset, ids=["person"])

    with pytest.raises(ValueError, match="different questions"):
        check_comparable({**report, "dataset_hash": "other"}, dataset)

    with pytest.raises(ValueError, match="only some"):
        check_comparable(report, dataset, ids=["person"])

    # The retrieval baseline lies next to the answer baseline.
    with pytest.raises(ValueError, match="not a report"):
        check_comparable({**report, "results": [{"id": "person", "hit": True}]}, dataset)
