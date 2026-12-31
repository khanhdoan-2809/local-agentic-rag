"""Bedrock client: the real agent loop against a fake converse(). No AWS calls."""

from __future__ import annotations

import pytest
from botocore.exceptions import ReadTimeoutError
from fakes import FakeMemory, FakeRetriever, make_settings

from rag_assistant.agent import AgenticRAG
from rag_assistant.agent.bedrock_llm import BedrockChatClient
from rag_assistant.models import RetrievedChunk
from rag_assistant.usage import LLMUsage, count_into

CHUNK = RetrievedChunk(
    chunk_id="0123456789abcdef01234567",
    text="The maximum loan-to-value ratio is 80 percent.",
    source="loan_policy.md",
    page=0,
    score=1.0,
)

ANSWER = [{"text": f"Max LTV is 80% [[{CHUNK.chunk_id}]]."}]
SEARCH = [{"toolUse": {"toolUseId": "t1", "name": "search_documents", "input": {"query": "LTV"}}}]


class FakeBedrock:
    """Returns the scripted replies in order and records each request."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []

    def converse(self, **request):
        self.requests.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return {
            "output": {"message": {"role": "assistant", "content": reply}},
            "usage": {"inputTokens": 100, "outputTokens": 10, "totalTokens": 110},
        }


def make_agent(tmp_path, *replies, **settings):
    settings = make_settings(
        tmp_path, llm_provider="bedrock", bedrock_model_id="test-bedrock", **settings
    )
    bedrock = FakeBedrock(*replies)
    agent = AgenticRAG(
        settings=settings,
        retriever=FakeRetriever([CHUNK]),
        llm=BedrockChatClient(settings, client=bedrock),
        memory=FakeMemory(),
    )
    return agent, bedrock


def roles(request):
    return [turn["role"] for turn in request["messages"]]


def test_agent_searches_and_answers_on_bedrock(tmp_path):
    agent, bedrock = make_agent(tmp_path, SEARCH, ANSWER)

    result = agent.run("What is the max LTV?")

    assert f"[[{CHUNK.chunk_id}]]" in result.answer
    first, second = bedrock.requests
    assert first["modelId"] == "test-bedrock"
    assert first["system"][0]["text"].startswith("You are")
    # Question, the code's first search (a toolUse with no empty text), its result.
    assert roles(first) == ["user", "assistant", "user"]
    assert first["messages"][1]["content"] == [{"toolUse": {
        "toolUseId": "call_first_search",
        "name": "search_documents",
        "input": {"query": "What is the max LTV?"},
    }}]
    assert "toolResult" in first["messages"][2]["content"][0]
    # The model's own search was translated back and forth.
    assert roles(second) == ["user", "assistant", "user", "assistant", "user"]


def test_the_tokens_of_every_call_are_added_up(tmp_path):
    agent, _ = make_agent(tmp_path, SEARCH, ANSWER)
    usage = LLMUsage()

    with count_into(usage):
        agent.run("What is the max LTV?")

    assert (usage.calls, usage.input_tokens, usage.output_tokens) == (2, 200, 20)


def test_last_call_after_search_budget(tmp_path):
    agent, bedrock = make_agent(tmp_path, SEARCH, ANSWER, max_agent_tool_calls=2)

    agent.run("What is the max LTV?")

    last = bedrock.requests[-1]
    # The tool result and the "budget exhausted" note share one user turn.
    assert roles(last) == ["user", "assistant", "user", "assistant", "user"]
    assert [list(block) for block in last["messages"][-1]["content"]] == [["toolResult"], ["text"]]
    # The agent sent no tools, but Converse still needs toolConfig.
    assert last["toolConfig"]["tools"][0]["toolSpec"]["name"] == "search_documents"


def test_read_timeout_becomes_timeout_error(tmp_path):
    agent, _ = make_agent(tmp_path, ReadTimeoutError(endpoint_url="https://bedrock"))

    with pytest.raises(TimeoutError):
        agent.run("What is the max LTV?")
