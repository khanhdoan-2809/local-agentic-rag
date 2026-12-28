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
from rag_assistant.agent.rag_agent import (
    EMPTY_INDEX_MESSAGE,
    NO_VALID_CITATION_MESSAGE,
    NOT_FOUND_MESSAGE,
)
from rag_assistant.agent.small_talk import small_talk_reply
from rag_assistant.models import RetrievedChunk

CHUNK = RetrievedChunk(
    chunk_id="0123456789abcdef01234567",
    text="The maximum loan-to-value ratio is 80 percent.",
    source="loan_policy.md",
    page=0,
    score=1.0,
)


def make_agent(tmp_path, steps, results=(CHUNK,), chunk_count=10, **settings_overrides):
    llm = ScriptedLLM(steps)
    retriever = FakeRetriever(list(results), chunk_count=chunk_count)
    agent = AgenticRAG(
        settings=make_settings(tmp_path, **settings_overrides),
        retriever=retriever,
        llm=llm,
        memory=FakeMemory(),
    )
    return agent, llm, retriever


def test_question_is_searched_before_the_llm_answers(tmp_path):
    agent, llm, retriever = make_agent(
        tmp_path, [cite_first_evidence("Max LTV is 80% [[{chunk_id}]].")]
    )

    result = agent.run("What is the max LTV?")

    # The code searched with the question itself; the LLM never had to ask.
    assert retriever.queries == ["What is the max LTV?"]
    sent = llm.calls[0]["messages"]
    assert sent[-2]["tool_calls"][0]["function"]["name"] == "search_documents"
    assert sent[-1]["role"] == "tool"
    assert CHUNK.chunk_id in sent[-1]["content"]
    assert f"[[{CHUNK.chunk_id}]]" in result.answer
    assert [s.chunk_id for s in result.sources] == [CHUNK.chunk_id]
    assert [a.action for a in result.activities] == ["search_documents"]


def test_llm_can_search_again_with_its_own_query(tmp_path):
    agent, _, retriever = make_agent(
        tmp_path,
        [search_call("loan to value"), cite_first_evidence("Max LTV is 80% [[{chunk_id}]].")],
    )

    result = agent.run("What is the max LTV?")

    assert retriever.queries == ["What is the max LTV?", "loan to value"]
    assert [a.action for a in result.activities] == ["search_documents", "search_documents"]


def test_question_is_searched_even_after_a_not_found_turn(tmp_path):
    # The bug: after a "not found" answer, the model skipped searching on the
    # next question and answered from general knowledge.
    agent, _, retriever = make_agent(
        tmp_path,
        [answer(NOT_FOUND_MESSAGE), cite_first_evidence("Tối đa 400 triệu đồng [[{chunk_id}]].")],
    )

    first = agent.run("Lãi suất cho vay là bao nhiêu?")
    second = agent.run(
        "Khoản cho vay có mức giá trị nhỏ là bao nhiêu tiền?", session_id=first.session_id
    )

    assert retriever.queries == [
        "Lãi suất cho vay là bao nhiêu?",
        "Khoản cho vay có mức giá trị nhỏ là bao nhiêu tiền?",
    ]
    assert second.sources


def test_not_found_turn_is_not_kept_in_the_history(tmp_path):
    agent, llm, _ = make_agent(
        tmp_path,
        [answer(NOT_FOUND_MESSAGE), cite_first_evidence("80% [[{chunk_id}]]")],
    )

    first = agent.run("What is the pet policy?")
    agent.run("What is the max LTV?", session_id=first.session_id)

    second_request = llm.calls[1]["messages"]
    assert not any(m.get("content") == NOT_FOUND_MESSAGE for m in second_request)
    assert {"role": "user", "content": "What is the pet policy?"} not in second_request


def test_empty_index_is_answered_without_the_llm_or_search(tmp_path):
    agent, llm, retriever = make_agent(tmp_path, [], results=(), chunk_count=0)

    result = agent.run("What is the max LTV?")

    assert result.answer == EMPTY_INDEX_MESSAGE
    assert llm.calls == []
    assert retriever.queries == []
    assert [a.action for a in result.activities] == ["empty_index"]


def test_no_search_results_is_answered_without_the_llm(tmp_path):
    agent, llm, retriever = make_agent(tmp_path, [], results=())

    result = agent.run("What is the max LTV?")

    assert result.answer == NOT_FOUND_MESSAGE
    assert llm.calls == []
    assert retriever.queries == ["What is the max LTV?"]
    assert result.sources == []


def test_greeting_is_answered_without_the_llm_or_search(tmp_path):
    agent, llm, retriever = make_agent(tmp_path, [])  # the fake LLM fails if called

    result = agent.run("hi")

    assert result.answer == small_talk_reply("hi")
    assert llm.calls == []
    assert retriever.queries == []
    assert result.sources == []
    assert [a.action for a in result.activities] == ["small_talk"]


def test_answer_without_a_citation_is_not_shown(tmp_path):
    # General knowledge has no citation, so it never reaches the user.
    agent, _, retriever = make_agent(tmp_path, [answer("Usually 1 to 5 million VND.")])

    result = agent.run("How big is a small loan?")

    assert result.answer == NO_VALID_CITATION_MESSAGE
    assert retriever.queries == ["How big is a small loan?"]
    assert result.sources == []


def test_invented_citation_is_replaced_with_a_safe_message(tmp_path):
    invented_id = "f" * 24
    agent, *_ = make_agent(tmp_path, [search_call("ltv"), answer(f"LTV is 95% [[{invented_id}]].")])

    result = agent.run("What is the max LTV?")

    assert result.answer == NO_VALID_CITATION_MESSAGE
    assert result.sources == []


OTHER = RetrievedChunk(
    chunk_id="89abcdef0123456789abcdef",
    text="For a second home the maximum loan-to-value ratio is 70 percent.",
    source="loan_policy.md",
    page=0,
    score=0.9,
)


@pytest.mark.parametrize(
    "cited",
    [
        "[[{a}]] [[{b}]]",
        "[[{a}], [{b}]]",  # what qwen2.5:7b actually wrote
        "[{a}, {b}]",
        "[[{a}]][[{b}]]",
        "[[{a}], [{b}], [ffffffffffffffffffffffff]]",  # an invented ID is dropped
    ],
)
def test_grouped_citations_are_accepted_and_rewritten(tmp_path, cited):
    citation = cited.format(a=CHUNK.chunk_id, b=OTHER.chunk_id)
    agent, *_ = make_agent(
        tmp_path,
        [answer(f"80%, or 70% for a second home {citation}. See steps [1, 2].")],
        results=(CHUNK, OTHER),
    )

    result = agent.run("What is the max LTV?")

    assert result.answer == (
        f"80%, or 70% for a second home [[{CHUNK.chunk_id}]] [[{OTHER.chunk_id}]]."
        " See steps [1, 2]."
    )
    assert [s.chunk_id for s in result.sources] == [CHUNK.chunk_id, OTHER.chunk_id]


def test_saying_not_found_in_vietnamese_is_allowed(tmp_path):
    agent, *_ = make_agent(tmp_path, [search_call("chính sách thú cưng"), answer(NOT_FOUND_MESSAGE)])

    result = agent.run("Chính sách thú cưng là gì?")

    assert result.answer == NOT_FOUND_MESSAGE


def test_saying_not_found_in_english_gives_the_fixed_message(tmp_path):
    agent, *_ = make_agent(
        tmp_path, [search_call("pet policy"), answer("I could not find this in the documents.")]
    )

    result = agent.run("What is the pet policy?")

    assert result.answer == NOT_FOUND_MESSAGE


def test_guess_after_not_found_is_dropped(tmp_path):
    # The exact shape of the bad answer: "not found", then a made-up "usual" value.
    agent, *_ = make_agent(
        tmp_path,
        [
            answer(
                "Không tìm thấy thông tin này trong tài liệu.\n\n"
                "Tuy nhiên, thông thường mức này từ 1 triệu đến 5 triệu đồng."
            )
        ],
    )

    result = agent.run("Khoản cho vay có mức giá trị nhỏ là bao nhiêu tiền?")

    assert result.answer == NOT_FOUND_MESSAGE
    assert result.sources == []


def test_tool_budget_forces_a_final_answer_without_tools(tmp_path):
    agent, llm, retriever = make_agent(
        tmp_path,
        [search_call("ltv"), answer(f"80% [[{CHUNK.chunk_id}]]")],
        max_agent_tool_calls=1,
    )

    result = agent.run("What is the max LTV?")

    # The automatic first search used the whole budget, so "ltv" never ran.
    assert retriever.queries == ["What is the max LTV?"]
    assert "limit_reached" in [a.action for a in result.activities]
    assert len(llm.calls) == 2
    assert llm.calls[1]["tools"] is None  # the last call offers no tools
    assert result.sources


def test_duplicate_search_is_skipped(tmp_path):
    agent, _, retriever = make_agent(
        tmp_path,
        [
            search_call("ltv", call_id="call_1"),
            search_call("  LTV ", call_id="call_2"),
            answer("I could not find more detail."),
        ],
    )

    result = agent.run("What is the max LTV?")

    assert retriever.queries == ["What is the max LTV?", "ltv"]
    assert [a.action for a in result.activities] == [
        "search_documents",
        "search_documents",
        "duplicate_search_skipped",
    ]


def test_searching_the_question_again_is_a_duplicate(tmp_path):
    agent, _, retriever = make_agent(
        tmp_path,
        [search_call("what is the MAX ltv?"), answer(f"80% [[{CHUNK.chunk_id}]]")],
    )

    result = agent.run("What is the max LTV?")

    assert retriever.queries == ["What is the max LTV?"]
    assert "duplicate_search_skipped" in [a.action for a in result.activities]


def test_conversation_history_is_sent_on_the_next_turn(tmp_path):
    agent, llm, _ = make_agent(
        tmp_path,
        [cite_first_evidence("Max LTV is 80% [[{chunk_id}]]."), cite_first_evidence("Yes [[{chunk_id}]].")],
    )

    first = agent.run("What is the max LTV?")
    agent.run("Is that for all loans?", session_id=first.session_id)

    second_request = llm.calls[1]["messages"]
    assert {"role": "user", "content": "What is the max LTV?"} in second_request
    assert {"role": "assistant", "content": first.answer} in second_request


def test_empty_question_is_rejected(tmp_path):
    agent, *_ = make_agent(tmp_path, [])

    with pytest.raises(ValueError):
        agent.run("   ")
