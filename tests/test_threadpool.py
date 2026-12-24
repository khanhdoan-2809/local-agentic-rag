"""Module 5: thread-pool exhaustion and backpressure.

FastAPI runs every sync (`def`) endpoint in one shared thread pool: 40
threads by default (AnyIO's limiter). A chat holds its thread for the whole
LLM call, which can take minutes. These tests shrink the pool to 1 thread
and hold that thread inside an LLM call, so "the pool is full" is a fact of
the test, not a matter of timing.
"""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any

import anyio.to_thread
import pytest
from fakes import build_app, cite_first_evidence, make_settings
from fastapi.testclient import TestClient

from rag_assistant import api
from rag_assistant.observability.metrics import CHAT_FAILURES
from rag_assistant.security import ConcurrencyLimit


class BlockingLLM:
    """An LLM call that does not return until the test releases it."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()
        self._reply = cite_first_evidence("Max LTV is 80% [[{chunk_id}]].")

    def complete(self, messages: list[dict], tools: list[dict] | None = None) -> Any:
        self.entered.set()
        if not self.release.wait(timeout=10):
            raise TimeoutError("test never released the LLM")
        return SimpleNamespace(choices=[SimpleNamespace(message=self._reply(messages))])


def one_worker_thread() -> None:
    """Runs inside the server's event loop: shrink its thread pool to 1."""
    anyio.to_thread.current_default_thread_limiter().total_tokens = 1


def in_background(call, *args, **kwargs) -> tuple[threading.Thread, dict]:
    """Start an HTTP call in its own thread; the response lands in result["response"]."""
    result: dict = {}

    def run() -> None:
        result["response"] = call(*args, **kwargs)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, result


@pytest.fixture
def server(monkeypatch, tmp_path, documents):
    """The real API (lifespan included) over the fake-wired app."""

    def start(**settings):
        app = build_app(make_settings(tmp_path, warmup_on_startup=False, **settings))
        app.ingestion.ingest()
        app.agent.llm = BlockingLLM()
        monkeypatch.setattr(api.dependencies, "get_application", lambda: app)
        return app

    return start


CHAT = {"message": "What is the max LTV?"}


def test_health_answers_while_every_worker_thread_is_busy(server):
    app = server(max_concurrent_chats=0)

    with TestClient(api.app) as client:
        assert client.portal is not None  # set inside `with`: the server is running
        client.portal.call(one_worker_thread)

        chat, chat_result = in_background(client.post, "/api/v1/chat", json=CHAT)
        assert app.agent.llm.entered.wait(timeout=5)  # the only thread is now busy

        health, health_result = in_background(client.get, "/health")
        health.join(timeout=3)
        health_was_stuck = health.is_alive()

        app.agent.llm.release.set()
        chat.join(timeout=5)
        health.join(timeout=5)

    # A sync /health would wait for the chat's thread: a health check that
    # times out gets a healthy server restarted.
    assert not health_was_stuck
    assert health_result["response"].status_code == 200
    assert chat_result["response"].status_code == 200


def test_chat_over_the_limit_gets_a_fast_503_with_retry_after(server):
    app = server(max_concurrent_chats=1)
    busy_before = CHAT_FAILURES.labels(reason="busy")._value.get()

    with TestClient(api.app) as client:
        first, first_result = in_background(client.post, "/api/v1/chat", json=CHAT)
        assert app.agent.llm.entered.wait(timeout=5)  # the one slot is taken

        second = client.post("/api/v1/chat", json=CHAT)

        app.agent.llm.release.set()
        first.join(timeout=5)
        third = client.post("/api/v1/chat", json=CHAT)  # the slot was given back

    assert second.status_code == 503
    assert int(second.headers["Retry-After"]) > 0
    assert first_result["response"].status_code == 200
    assert third.status_code == 200
    assert CHAT_FAILURES.labels(reason="busy")._value.get() == busy_before + 1
    assert app.chat_slots.in_use == 0


def test_a_failed_chat_gives_its_slot_back(server):
    app = server(max_concurrent_chats=1)
    app.agent.llm.release.set()
    app.agent.llm.complete = lambda *args, **kwargs: 1 / 0  # the LLM call crashes

    with TestClient(api.app) as client:
        assert client.post("/api/v1/chat", json=CHAT).status_code == 502

    assert app.chat_slots.in_use == 0


# ---------- ConcurrencyLimit ----------


def test_slots_run_out_and_come_back():
    limit = ConcurrencyLimit(2)

    assert [limit.try_acquire() for _ in range(3)] == [True, True, False]
    limit.release()
    assert limit.try_acquire()
    assert limit.in_use == 2


def test_limit_zero_never_refuses():
    limit = ConcurrencyLimit(0)

    assert all(limit.try_acquire() for _ in range(100))


def test_release_without_acquire_is_a_bug():
    with pytest.raises(RuntimeError):
        ConcurrencyLimit(1).release()
