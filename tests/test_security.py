"""Rate limiting: unit tests, then the HTTP behaviour (429).

The Redis-backed limiter is tested against a real Redis in
test_redis_integration.py.
"""

from __future__ import annotations

import logging

import pytest
from fakes import build_app, make_limiter, make_settings
from fastapi.testclient import TestClient
from redis import Redis

from rag_assistant import api
from rag_assistant.security import RateLimiter
from rag_assistant.security import rate_limit as rate_limit_module

# ---------- RateLimiter ----------


class FakeClock:
    """Replaces time.time() inside rate_limit.py, so tests control the minute."""

    def __init__(self, now: float) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch) -> FakeClock:
    # 10 s into a minute: the window ends in 50 s.
    fake = FakeClock(now=600.0 + 10)
    monkeypatch.setattr(rate_limit_module.time, "time", fake)
    return fake


def test_limit_zero_means_the_limiter_is_off():
    limiter = make_limiter(0)

    results = [limiter.check("alice") for _ in range(100)]

    assert all(result.allowed for result in results)


def test_requests_over_the_limit_are_refused_until_the_window_ends(clock):
    limiter = make_limiter(2)

    first, second, third = (limiter.check("alice") for _ in range(3))

    assert (first.allowed, second.allowed, third.allowed) == (True, True, False)
    assert (first.remaining, second.remaining, third.remaining) == (1, 0, 0)
    assert third.retry_after == 50


def test_a_new_minute_starts_a_new_count(clock):
    limiter = make_limiter(1)
    assert limiter.check("alice").allowed
    assert not limiter.check("alice").allowed

    clock.now += 60

    assert limiter.check("alice").allowed


def test_each_client_has_its_own_count(clock):
    limiter = make_limiter(1)

    assert limiter.check("alice").allowed
    assert limiter.check("bob").allowed
    assert not limiter.check("alice").allowed


def test_limiter_fails_open_and_warns_once_when_redis_is_down(caplog):
    # Nothing listens on port 1, so every Redis call fails fast.
    down = Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.2)
    limiter = RateLimiter(1, redis=down)

    with caplog.at_level(logging.WARNING, logger=rate_limit_module.__name__):
        results = [limiter.check("alice") for _ in range(3)]

    assert all(result.allowed for result in results)
    warnings = [r for r in caplog.records if "cannot reach Redis" in r.getMessage()]
    assert len(warnings) == 1


# ---------- Through the API ----------


@pytest.fixture
def client(monkeypatch, tmp_path):
    """API with 2 requests per minute for each user."""
    app = build_app(make_settings(tmp_path, rate_limit_per_minute=2))  # empty index: no LLM
    monkeypatch.setattr(api.dependencies, "get_application", lambda: app)
    return TestClient(api.app)


def call(client: TestClient, user: str, path: str = "chat") -> int:
    body = {"message": "hello there"} if path == "chat" else {}
    headers = {"Authorization": f"Bearer {user}"}
    return client.post(f"/api/v1/{path}", json=body, headers=headers).status_code


def test_third_request_in_a_minute_is_429_with_retry_after(client, clock):
    assert [call(client, "alice") for _ in range(3)] == [200, 200, 429]

    response = client.post("/api/v1/chat", json={"message": "hello there"})
    assert response.headers["Retry-After"] == "50"


def test_one_users_limit_does_not_block_another(client, clock):
    for _ in range(3):
        call(client, "alice")

    assert call(client, "bob") == 200


def test_a_refused_ingest_does_not_use_up_the_limit(client, clock):
    assert [call(client, "reader", "ingest") for _ in range(3)] == [403, 403, 403]

    assert call(client, "reader") == 200


def test_health_needs_no_login_and_is_never_limited(client):
    assert {client.get("/health").status_code for _ in range(5)} == {200}
