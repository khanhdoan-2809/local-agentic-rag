from __future__ import annotations

import pytest
from fakes import (
    FakeRetriever,
    ScriptedLLM,
    answer,
    cite_first_evidence,
    make_settings,
    search_call,
)

from rag_assistant.agent import AgenticRAG
from rag_assistant.agent.rag_agent import NO_VALID_CITATION_MESSAGE
from rag_assistant.agent.small_talk import small_talk_reply
from rag_assistant.models import RetrievedChunk

CHUNK = RetrievedChunk(
    chunk_id="0123456789abcdef01234567",
    text="The maximum loan-to-value ratio is 80 percent.",
    source="loan_policy.md",
    page=0,
    score=1.0,
)


def make_agent(tmp_path, steps, results=(CHUNK,), **settings_overrides):
    llm = ScriptedLLM(steps)
    retriever = FakeRetriever(list(results))
    agent = AgenticRAG(
        settings=make_settings(tmp_path, **settings_overrides),
        retriever=retriever,
        llm=llm,
    )
    return agent, llm, retriever


def test_searches_then_answers_with_a_valid_citation(tmp_path):
    agent, _, retriever = make_agent(
        tmp_path,
        [search_call("loan to value"), cite_first_evidence("Max LTV is 80% [[{chunk_id}]].")],
    )

    result = agent.run("What is the max LTV?")

    assert retriever.queries == ["loan to value"]
    assert f"[[{CHUNK.chunk_id}]]" in result.answer
    assert [s.chunk_id for s in result.sources] == [CHUNK.chunk_id]
    assert [a.action for a in result.activities] == ["search_documents"]


def test_greeting_is_answered_without_the_llm_or_search(tmp_path):
    agent, llm, retriever = make_agent(tmp_path, [])  # the fake LLM fails if called

    result = agent.run("hi")

    assert result.answer == small_talk_reply("hi")
    assert llm.calls == []
    assert retriever.queries == []
    assert result.sources == []
    assert [a.action for a in result.activities] == ["small_talk"]


def test_general_question_can_be_answered_without_searching(tmp_path):
    agent, _, retriever = make_agent(tmp_path, [answer("I'm fine, thanks! How can I help?")])

    result = agent.run("How are you today?")

    assert result.answer == "I'm fine, thanks! How can I help?"
    assert retriever.queries == []
    assert result.sources == []


def test_invented_citation_is_replaced_with_a_safe_message(tmp_path):
    invented_id = "f" * 24
    agent, *_ = make_agent(tmp_path, [search_call("ltv"), answer(f"LTV is 95% [[{invented_id}]].")])

    result = agent.run("What is the max LTV?")

    assert result.answer == NO_VALID_CITATION_MESSAGE
    assert result.sources == []


def test_saying_not_found_in_vietnamese_is_allowed(tmp_path):
    not_found = "Không tìm thấy thông tin này trong tài liệu."
    agent, *_ = make_agent(tmp_path, [search_call("chính sách thú cưng"), answer(not_found)])

    result = agent.run("Chính sách thú cưng là gì?")

    assert result.answer == not_found


def test_saying_not_found_without_a_citation_is_allowed(tmp_path):
    agent, *_ = make_agent(
        tmp_path, [search_call("pet policy"), answer("I could not find this in the documents.")]
    )

    result = agent.run("What is the pet policy?")

    assert result.answer == "I could not find this in the documents."


def test_tool_budget_forces_a_final_answer_without_tools(tmp_path):
    agent, llm, _ = make_agent(
        tmp_path,
        [search_call("ltv"), cite_first_evidence("80% [[{chunk_id}]]")],
        max_agent_tool_calls=1,
    )

    result = agent.run("What is the max LTV?")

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

    assert retriever.queries == ["ltv"]
    assert [a.action for a in result.activities] == [
        "search_documents",
        "duplicate_search_skipped",
    ]


def test_conversation_history_is_sent_on_the_next_turn(tmp_path):
    agent, llm, _ = make_agent(tmp_path, [answer("Hi Sam!"), answer("Your name is Sam.")])

    first = agent.run("My name is Sam")
    agent.run("What is my name?", session_id=first.session_id)

    second_request = llm.calls[1]["messages"]
    assert {"role": "user", "content": "My name is Sam"} in second_request
    assert {"role": "assistant", "content": "Hi Sam!"} in second_request


def test_empty_question_is_rejected(tmp_path):
    agent, *_ = make_agent(tmp_path, [])

    with pytest.raises(ValueError):
        agent.run("   ")
