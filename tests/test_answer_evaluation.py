from __future__ import annotations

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
from rag_assistant.answer_evaluation import OUTCOMES, has_fact, score_answer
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
