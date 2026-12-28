"""Keep-alive and startup warm-up: no ~15 s cold start for the first question."""

from __future__ import annotations

import io
import json
import threading
import urllib.request
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fakes import FakeMemory, FakeRetriever, ScriptedLLM, answer, build_app, make_settings
from fastapi.testclient import TestClient

from rag_assistant import api
from rag_assistant.agent import AgenticRAG, OllamaChatClient
from rag_assistant.application import Application
from rag_assistant.config import _bool_from_env, _keep_alive_from_env
from rag_assistant.models import RetrievedChunk

# ---------- Settings ----------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("-1", "-1s"), ("0", "0s"), ("300", "300s"), ("30m", "30m"), ("24h", "24h"), ("", "")],
)
def test_keep_alive_setting_becomes_an_ollama_duration(monkeypatch, raw, expected):
    monkeypatch.setenv("LLM_KEEP_ALIVE", raw)

    assert _keep_alive_from_env() == expected


def test_keep_alive_rejects_a_value_ollama_cannot_parse(monkeypatch):
    monkeypatch.setenv("LLM_KEEP_ALIVE", "forever")

    with pytest.raises(ValueError, match="LLM_KEEP_ALIVE"):
        _keep_alive_from_env()


@pytest.mark.parametrize(("raw", "expected"), [("true", True), ("0", False), ("", True)])
def test_warmup_flag(monkeypatch, raw, expected):
    monkeypatch.setenv("WARMUP_ON_STARTUP", raw)

    assert _bool_from_env("WARMUP_ON_STARTUP", True) is expected


# ---------- Keep-alive on every LLM call ----------


class RecordingCompletions:
    def __init__(self) -> None:
        self.kwargs: dict = {}

    def create(self, **kwargs):
        self.kwargs = kwargs
        return "response"


def make_llm_client(tmp_path, keep_alive: str):
    client = OllamaChatClient(make_settings(tmp_path, llm_keep_alive=keep_alive))
    completions = RecordingCompletions()
    # Swap the OpenAI SDK client for a recorder (Any: a deliberate duck-typed stand-in).
    client.client = cast(Any, SimpleNamespace(chat=SimpleNamespace(completions=completions)))
    return client, completions


def test_every_llm_call_asks_ollama_to_keep_the_model_loaded(tmp_path):
    client, completions = make_llm_client(tmp_path, "-1s")

    client.complete([{"role": "user", "content": "hi"}])

    assert completions.kwargs["extra_body"] == {"keep_alive": "-1s"}


def test_empty_keep_alive_leaves_the_ollama_default(tmp_path):
    client, completions = make_llm_client(tmp_path, "")

    client.complete([{"role": "user", "content": "hi"}])

    assert "extra_body" not in completions.kwargs


# ---------- Warm-up ----------


def test_agent_warm_up_uses_the_same_prompt_prefix_as_a_real_question(tmp_path):
    llm = ScriptedLLM([answer("Xin chào!"), answer("Xin chào!")])
    chunk = RetrievedChunk(
        chunk_id="0123456789abcdef01234567", text="Hello.", source="a.md", page=0, score=1.0
    )
    agent = AgenticRAG(
        settings=make_settings(tmp_path),
        retriever=FakeRetriever([chunk]),
        llm=llm,
        memory=FakeMemory(),
    )

    agent.warm_up()
    agent.run("How are you today?")  # not small talk, so it reaches the LLM

    warm, real = llm.calls
    # Ollama reuses its prompt cache only for an identical prefix: system prompt + tools.
    assert warm["messages"][0] == real["messages"][0]
    assert warm["tools"] == real["tools"]


def make_warmable(calls: list[str], llm_warm_up=None) -> Any:
    """Just the parts of Application that warm_up() touches.

    Typed Any on purpose: it stands in for an Application by duck typing.
    """
    return SimpleNamespace(
        agent=SimpleNamespace(warm_up=llm_warm_up or (lambda: calls.append("llm"))),
        local_embedder=SimpleNamespace(embed=lambda texts: calls.append("embedder")),
        reranker=SimpleNamespace(rerank=lambda query, chunks: calls.append("reranker")),
        warmup_status="pending",
    )


def test_warm_up_loads_the_chat_embedding_and_reranker_models():
    calls: list[str] = []
    app = make_warmable(calls)

    Application.warm_up(app)

    assert calls == ["llm", "embedder", "reranker"]
    assert app.warmup_status == "done"


def test_a_failed_warm_up_step_does_not_stop_the_others():
    calls: list[str] = []

    def ollama_down():
        raise ConnectionError("Ollama is not running")

    app = make_warmable(calls, llm_warm_up=ollama_down)

    Application.warm_up(app)

    assert calls == ["embedder", "reranker"]
    assert app.warmup_status == "failed"


# ---------- API startup and /ready ----------


def test_api_startup_warms_up_in_the_background(monkeypatch, app):
    warmed = threading.Event()
    app.warm_up = warmed.set
    monkeypatch.setattr(api.dependencies, "get_application", lambda: app)

    with TestClient(api.app):
        assert warmed.wait(timeout=5)


def test_api_startup_skips_warm_up_when_turned_off(monkeypatch, tmp_path):
    app = build_app(make_settings(tmp_path, warmup_on_startup=False))
    app.warm_up = lambda: pytest.fail("warm-up should not run")
    monkeypatch.setattr(api.dependencies, "get_application", lambda: app)

    with TestClient(api.app) as client:
        assert client.get("/health").status_code == 200


def fake_ollama_models(*args, **kwargs):
    return io.BytesIO(json.dumps({"data": [{"id": "test-model"}]}).encode())


@pytest.mark.parametrize(
    ("status", "ready"),
    [("running", False), ("pending", False), ("done", True), ("failed", True), ("off", True)],
)
def test_ready_waits_only_while_models_are_loading(
    monkeypatch, indexed_app, database_up, status, ready
):
    indexed_app.warmup_status = status
    monkeypatch.setattr(api.dependencies, "get_application", lambda: indexed_app)
    monkeypatch.setattr(urllib.request, "urlopen", fake_ollama_models)

    body = TestClient(api.app).get("/ready").json()

    assert body["warmup"] == status
    assert body["ready"] is ready
