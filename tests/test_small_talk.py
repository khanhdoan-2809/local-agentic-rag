"""Small-talk fast path: instant replies for greetings, never for real questions."""

from __future__ import annotations

import unicodedata

import pytest
from fakes import FakeMemory, FakeRetriever, ScriptedLLM, answer, make_settings
from fastapi.testclient import TestClient

from rag_assistant import api
from rag_assistant.agent import AgenticRAG
from rag_assistant.agent.rag_agent import SYSTEM_PROMPT
from rag_assistant.agent.small_talk import (
    ASSISTANT_NAME_EN,
    ASSISTANT_NAME_VI,
    REPLIES,
    normalize,
    small_talk_reply,
)
from rag_assistant.models import RetrievedChunk

# The agent searches before every LLM call, so the fake index needs a chunk.
CHUNK = RetrievedChunk(
    chunk_id="0123456789abcdef01234567",
    text="Pets are not covered by this policy.",
    source="policy.md",
    page=0,
    score=1.0,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  Xin CHÀO!! 👋 ", "xin chao"),
        ("Tên bạn là gì?", "ten ban la gi"),
        ("What's your name?", "whats your name"),
        ("Cảm ơn   nhiều", "cam on nhieu"),
        ("Đây", "day"),
    ],
)
def test_normalize(raw, expected):
    assert normalize(raw) == expected


@pytest.mark.parametrize(
    ("message", "kind", "language"),
    [
        ("hi", "greeting", "en"),
        ("Hello!", "greeting", "en"),
        ("xin chào", "greeting", "vi"),
        ("Xin chao", "greeting", "vi"),  # typed without accents
        ("What is your name?", "identity", "en"),
        ("tên bạn là gì", "identity", "vi"),
        ("Bạn là ai?", "identity", "vi"),
        ("cảm ơn", "thanks", "vi"),
        ("Thank you!", "thanks", "en"),
    ],
)
def test_small_talk_gets_a_reply_in_the_same_language(message, kind, language):
    assert small_talk_reply(message) == REPLIES[(kind, language)]


def test_decomposed_vietnamese_text_still_matches():
    # Some keyboards send "à" as "a" plus a separate accent mark.
    decomposed = unicodedata.normalize("NFD", "xin chào")
    assert decomposed != "xin chào"

    assert small_talk_reply(decomposed) == REPLIES[("greeting", "vi")]


@pytest.mark.parametrize(
    "message",
    [
        "chào bạn, lãi suất vay là bao nhiêu?",
        "hi, what is the max loan-to-value?",
        "cảm ơn, còn hồ sơ vay cần những gì?",
        "Tên khách hàng là gì trong hợp đồng?",
        "what is the name of the loan policy document?",
        "hello world program in python",
    ],
)
def test_a_real_question_is_never_small_talk(message):
    assert small_talk_reply(message) is None


def test_system_prompt_gives_the_assistant_its_name():
    assert ASSISTANT_NAME_VI in SYSTEM_PROMPT
    assert ASSISTANT_NAME_EN in SYSTEM_PROMPT


def test_small_talk_turn_is_kept_in_the_conversation(tmp_path):
    llm = ScriptedLLM([answer("Không tìm thấy thông tin này trong tài liệu.")])
    agent = AgenticRAG(
        settings=make_settings(tmp_path),
        retriever=FakeRetriever([CHUNK]),
        llm=llm,
        memory=FakeMemory(),
    )

    first = agent.run("xin chào")
    agent.run("What is the pet policy?", session_id=first.session_id)

    # The LLM sees the greeting and the canned reply as earlier turns.
    sent = llm.calls[0]["messages"]
    assert {"role": "user", "content": "xin chào"} in sent
    assert {"role": "assistant", "content": REPLIES[("greeting", "vi")]} in sent


def test_chat_api_answers_small_talk_without_the_llm(monkeypatch, app):
    app.agent.llm = ScriptedLLM([])  # the API would return 502 if the LLM were called
    monkeypatch.setattr(api.dependencies, "get_application", lambda: app)

    response = TestClient(api.app).post("/api/v1/chat", json={"message": "tên bạn là gì?"})

    body = response.json()
    assert response.status_code == 200
    assert body["answer"] == REPLIES[("identity", "vi")]
    assert [item["action"] for item in body["activities"]] == ["small_talk"]
