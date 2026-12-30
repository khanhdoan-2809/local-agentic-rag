"""Characterization tests for the agent loop's edge cases.

Written BEFORE refactoring AgenticRAG.run(): they pin down what the code does
today (unknown tools, bad tool arguments, empty replies...), so the refactor
can be checked against them. If one of these fails after a refactor, the
behaviour changed, whether or not the change looks harmless.
"""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest
from fakes import (
    FakeFunction,
    FakeMemory,
    FakeMessage,
    FakeRetriever,
    FakeToolCall,
    ScriptedLLM,
    answer,
    make_settings,
    search_call,
)

from rag_assistant.agent import AgenticRAG
from rag_assistant.agent.citations import _validate_citations
from rag_assistant.agent.prompts import NO_RESPONSE_MESSAGE, NOT_FOUND_MESSAGE
from rag_assistant.agent.rag_agent import _message_dict
from rag_assistant.models import RetrievedChunk

CHUNK = RetrievedChunk(
    chunk_id="0123456789abcdef01234567",
    text="The maximum loan-to-value ratio is 80 percent.",
    source="loan_policy.md",
    page=0,
    score=1.0,
)
CITED_ANSWER = f"Max LTV is 80% [[{CHUNK.chunk_id}]]."
QUESTION = "What is the max LTV?"


class FirstSearchOnlyRetriever(FakeRetriever):
    """Finds CHUNK for the first query only; every later search finds nothing."""

    def search(self, query: str) -> list[RetrievedChunk]:
        results = super().search(query)
        return results if len(self.queries) == 1 else []


def make_agent(tmp_path, steps, retriever=None):
    llm = ScriptedLLM(steps)
    retriever = retriever or FakeRetriever([CHUNK])
    agent = AgenticRAG(
        settings=make_settings(tmp_path), retriever=retriever, llm=llm, memory=FakeMemory()
    )
    return agent, llm, retriever


def tool_call(arguments: str, name: str = "search_documents") -> FakeMessage:
    """An LLM reply that calls a tool with raw (possibly broken) arguments."""
    return FakeMessage(
        tool_calls=[FakeToolCall(id="call_1", function=FakeFunction(name, arguments))]
    )


def tool_reply(llm: ScriptedLLM, call_id: str = "call_1") -> str:
    """What the agent sent back to the LLM for one tool call."""
    last_request = llm.calls[-1]["messages"]
    return next(
        m["content"]
        for m in last_request
        if m.get("role") == "tool" and m.get("tool_call_id") == call_id
    )


# ---------- Input checks ----------


def test_question_over_4000_characters_is_rejected(tmp_path):
    agent, llm, _ = make_agent(tmp_path, [])

    with pytest.raises(ValueError, match="too long"):
        agent.run("x" * 4001)

    assert llm.calls == []


# ---------- Tool calls the agent refuses ----------


def test_unknown_tool_gets_an_error_reply_and_the_loop_goes_on(tmp_path):
    agent, llm, retriever = make_agent(
        tmp_path, [search_call("anything", name="delete_everything"), answer(CITED_ANSWER)]
    )

    result = agent.run(QUESTION)

    assert tool_reply(llm) == "Unsupported tool: delete_everything"
    assert retriever.queries == [QUESTION]  # nothing else was searched
    assert result.answer == CITED_ANSWER
    # Today an unknown tool leaves no activity behind (but uses up budget).
    assert [a.action for a in result.activities] == ["search_documents"]


@pytest.mark.parametrize(
    ("arguments", "reason"),
    [
        ("not json", "Expecting value"),
        (json.dumps(["a list"]), "must be a JSON object"),
        (json.dumps({"query": "   "}), "non-empty string"),
        (json.dumps({"query": 42}), "non-empty string"),
        (json.dumps({"query": "q" * 501}), "too long"),
    ],
)
def test_invalid_search_arguments_are_reported_back_to_the_llm(tmp_path, arguments, reason):
    agent, llm, retriever = make_agent(tmp_path, [tool_call(arguments), answer(CITED_ANSWER)])

    result = agent.run(QUESTION)

    reply = tool_reply(llm)
    assert reply.startswith("Invalid search request:")
    assert reason in reply
    assert retriever.queries == [QUESTION]
    assert result.activities[-1].action == "invalid_tool_request"
    assert reason in result.activities[-1].detail
    assert result.answer == CITED_ANSWER


def test_a_later_search_with_no_results_tells_the_llm_so(tmp_path):
    agent, llm, _ = make_agent(
        tmp_path,
        [search_call("pet policy"), answer(CITED_ANSWER)],
        retriever=FirstSearchOnlyRetriever([CHUNK]),
    )

    result = agent.run(QUESTION)

    assert tool_reply(llm) == "No relevant document chunks were found for this query."
    assert [(a.action, a.result_count) for a in result.activities] == [
        ("search_documents", 1),
        ("search_documents", 0),
    ]
    # Evidence from the first search can still be cited.
    assert [s.chunk_id for s in result.sources] == [CHUNK.chunk_id]


# ---------- What the LLM sees on each call ----------


def test_each_llm_call_has_all_earlier_messages_exactly_once(tmp_path):
    agent, llm, _ = make_agent(
        tmp_path, [search_call("fees"), search_call("age limit"), answer(CITED_ANSWER)]
    )

    agent.run(QUESTION)

    first, second, last = [call["messages"] for call in llm.calls]

    assert [m["role"] for m in first] == ["system", "user", "assistant", "tool"]
    assert second[: len(first)] == first
    assert [m["role"] for m in second[len(first) :]] == ["assistant", "tool"]
    assert last[: len(second)] == second
    # The budget (3 searches) is used up, so the last call also says to stop.
    assert [m["role"] for m in last[len(second) :]] == ["assistant", "tool", "system"]


def test_run_tools_returns_its_changes_and_leaves_the_state_alone(tmp_path):
    # A change made in place works in memory, but is lost when a saved state is loaded.
    agent, _, _ = make_agent(tmp_path, [])
    state: Any = {
        "messages": [search_call("fees").model_dump()],
        "activities": [],
        "evidence": {},
        "searched_queries": {"what is the max ltv?"},
        "tool_calls_used": 1,
    }
    before = copy.deepcopy(state)

    update = agent._run_tools(state)

    assert state == before
    assert update["evidence"] == {CHUNK.chunk_id: CHUNK}
    assert update["searched_queries"] == {"what is the max ltv?", "fees"}
    assert update["tool_calls_used"] == 2


# ---------- Empty replies ----------


@pytest.mark.parametrize("content", [None, "", "   \n"])
def test_empty_llm_reply_gives_the_fixed_no_response_message(tmp_path, content):
    agent, llm, _ = make_agent(tmp_path, [FakeMessage(content=content), answer(CITED_ANSWER)])

    first = agent.run(QUESTION)
    second = agent.run("And the minimum?", session_id=first.session_id)

    assert first.answer == NO_RESPONSE_MESSAGE
    assert first.sources == []
    # A fallback reply is not remembered: the next turn's history is empty.
    assert llm.calls[1]["messages"][1] == {"role": "user", "content": "And the minimum?"}
    assert second.answer == CITED_ANSWER


# ---------- Helpers ----------


def test_message_dict_passes_a_dict_through_and_rejects_other_types():
    message = {"role": "assistant", "content": "hi"}

    assert _message_dict(message) is message
    with pytest.raises(TypeError):
        _message_dict(42)


def test_validate_citations_with_no_evidence_is_not_found():
    answer_text, sources = _validate_citations(f"80% [[{CHUNK.chunk_id}]]", {})

    assert (answer_text, sources) == (NOT_FOUND_MESSAGE, [])
