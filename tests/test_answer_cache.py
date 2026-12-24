"""Answer cache: shared by all chats for standalone questions, per chat for repeats."""

from __future__ import annotations

import logging

from fakes import FakeRetriever, ScriptedLLM, answer, cite_first_evidence, make_settings
from fastapi.testclient import TestClient

from rag_assistant import api
from rag_assistant.agent import AgenticRAG
from rag_assistant.agent.rag_agent import NOT_FOUND_MESSAGE
from rag_assistant.cache import TTLCache
from rag_assistant.models import RetrievedChunk

CHUNK = RetrievedChunk(
    chunk_id="0123456789abcdef01234567",
    text="The maximum loan-to-value ratio is 80 percent.",
    source="loan_policy.md",
    page=0,
    score=1.0,
)

LTV = "What is the max LTV?"
DOCUMENTS = "Which documents are required?"


def cited(text: str = "80% [[{chunk_id}]]"):
    return cite_first_evidence(text)


def make_agent(tmp_path, steps, cache: bool = True):
    llm = ScriptedLLM(steps)
    retriever = FakeRetriever([CHUNK])
    agent = AgenticRAG(
        settings=make_settings(tmp_path),
        retriever=retriever,
        llm=llm,
        answer_cache=TTLCache(max_size=100) if cache else None,
    )
    return agent, llm, retriever


def test_same_question_in_a_new_chat_is_a_shared_hit(tmp_path):
    agent, llm, _ = make_agent(tmp_path, [cited()])

    first = agent.run(LTV)
    second = agent.run(LTV)  # no session_id: a new chat

    assert len(llm.calls) == 1
    assert (first.cache_status, second.cache_status) == ("miss", "hit")
    assert second.answer == first.answer
    assert second.sources == first.sources
    assert [a.action for a in second.activities] == ["answer_cache_hit"]


def test_small_talk_does_not_turn_the_shared_cache_off(tmp_path):
    # The bug: one "hi" made every later question in that chat skip the cache.
    agent, llm, _ = make_agent(tmp_path, [cited()])

    chat = agent.run("hi").session_id
    first = agent.run(LTV, session_id=chat)
    other_chat = agent.run(LTV)

    assert first.cache_status == "miss"  # the shared cache was checked
    assert other_chat.cache_status == "hit"
    assert len(llm.calls) == 1


def test_same_question_again_in_the_same_chat_is_a_chat_hit(tmp_path):
    agent, llm, _ = make_agent(tmp_path, [cited(), cited("Payslips [[{chunk_id}]]")])

    chat = agent.run(LTV).session_id
    first = agent.run(DOCUMENTS, session_id=chat)  # after a document turn
    again = agent.run(DOCUMENTS, session_id=chat)

    assert first.cache_status == "chat_miss"  # only this chat's cache was checked
    assert again.cache_status == "chat_hit"
    assert again.answer == first.answer
    assert again.sources == first.sources
    assert len(llm.calls) == 2


def test_answer_given_after_document_turns_is_not_shared(tmp_path):
    # It may depend on the earlier turns ("what about the second one?"),
    # so another chat must not get it.
    agent, llm, _ = make_agent(
        tmp_path, [cited(), cited("Payslips [[{chunk_id}]]"), cited("Payslips [[{chunk_id}]]")]
    )

    chat = agent.run(LTV).session_id
    agent.run(DOCUMENTS, session_id=chat)
    other_chat = agent.run(DOCUMENTS)

    assert other_chat.cache_status == "miss"
    assert len(llm.calls) == 3


def test_chat_cache_is_private_to_its_chat(tmp_path):
    agent, llm, _ = make_agent(
        tmp_path, [cited(), cited("Payslips [[{chunk_id}]]"), cited(), cited("Other [[{chunk_id}]]")]
    )

    chat_a = agent.run(LTV).session_id
    agent.run(DOCUMENTS, session_id=chat_a)
    chat_b = agent.run(LTV).session_id  # shared hit: no LLM call
    in_b = agent.run(DOCUMENTS, session_id=chat_b)

    assert in_b.cache_status == "chat_miss"
    assert len(llm.calls) == 3


def test_fallback_replies_are_not_cached(tmp_path):
    agent, llm, _ = make_agent(tmp_path, [answer(NOT_FOUND_MESSAGE), answer(NOT_FOUND_MESSAGE)])

    chat = agent.run(LTV).session_id
    again = agent.run(LTV, session_id=chat)

    assert again.answer == NOT_FOUND_MESSAGE
    assert again.cache_status == "miss"
    assert len(llm.calls) == 2


def test_reingesting_documents_misses_the_old_answer(tmp_path):
    agent, llm, retriever = make_agent(tmp_path, [cited(), cited()])
    retriever.index_version = "v1"

    agent.run(LTV)
    retriever.index_version = "v2"  # what HybridRetriever.refresh() does after ingest
    after = agent.run(LTV)

    assert after.cache_status == "miss"
    assert len(llm.calls) == 2


def test_cache_status_is_off_without_a_cache(tmp_path):
    agent, *_ = make_agent(tmp_path, [cited()], cache=False)

    assert agent.run(LTV).cache_status == "off"


def test_small_talk_does_not_check_the_cache(tmp_path):
    agent, *_ = make_agent(tmp_path, [])

    assert agent.run("hi").cache_status == "not_checked"


def test_chat_log_has_the_cache_status(monkeypatch, caplog, indexed_app):
    indexed_app.agent.answer_cache = TTLCache(max_size=10)
    indexed_app.agent.llm = ScriptedLLM([cited()])
    monkeypatch.setattr(api.dependencies, "get_application", lambda: indexed_app)
    client = TestClient(api.app)

    with caplog.at_level(logging.INFO, logger="rag_assistant.api"):
        client.post("/api/v1/chat", json={"message": LTV})
        client.post("/api/v1/chat", json={"message": LTV})

    statuses = [
        record.fields["cache_status"]
        for record in caplog.records
        if record.getMessage() == "Chat completed"
    ]
    assert statuses == ["miss", "hit"]
