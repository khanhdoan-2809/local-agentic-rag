"""API keys and rate limiting: the code that decides who gets in, and how often.

Unit tests for the parts, then API tests for the HTTP behaviour (401, 429).
The Redis-backed limiter is tested against a real Redis in
test_redis_integration.py.
"""

from __future__ import annotations

import logging

import pytest
from fakes import build_app, make_settings
from fastapi.testclient import TestClient
from redis import Redis

from rag_assistant import api
from rag_assistant.security import RateLimiter, identify_client, parse_api_keys
from rag_assistant.security import rate_limit as rate_limit_module

ALICE_KEY = "test-key-alice-000000"
BOB_KEY = "test-key-bob-1111111111"


# ---------- parse_api_keys ----------


def test_parse_api_keys_maps_each_key_to_its_client_name():
    keys = parse_api_keys(f" alice:{ALICE_KEY} , bob:{BOB_KEY}, ")

    assert keys == {ALICE_KEY: "alice", BOB_KEY: "bob"}


def test_empty_api_keys_means_no_keys():
    assert parse_api_keys("") == {}


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (ALICE_KEY, "name:key"),  # no name
        ("alice:", "name:key"),  # no key
        ("alice:short", "too short"),
        (f"alice:{ALICE_KEY},bob:{ALICE_KEY}", "Duplicate"),
    ],
)
def test_bad_api_keys_fail_at_startup(raw, message):
    with pytest.raises(ValueError, match=message):
        parse_api_keys(raw)


# ---------- identify_client ----------


def test_identify_client_returns_the_name_for_a_known_key():
    keys = parse_api_keys(f"alice:{ALICE_KEY},bob:{BOB_KEY}")

    assert identify_client(keys, BOB_KEY) == "bob"


@pytest.mark.parametrize("presented", [None, "", "wrong-key-0000000000", "alice"])
def test_identify_client_rejects_missing_wrong_and_name_as_key(presented):
    # "alice" is the client NAME: it must never work as a password.
    keys = parse_api_keys(f"alice:{ALICE_KEY}")

    assert identify_client(keys, presented) is None


# ---------- RateLimiter (memory backend) ----------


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
    limiter = RateLimiter(0)

    results = [limiter.check("alice") for _ in range(100)]

    assert all(result.allowed for result in results)


def test_requests_over_the_limit_are_refused_until_the_window_ends(clock):
    limiter = RateLimiter(2)

    first, second, third = (limiter.check("alice") for _ in range(3))

    assert (first.allowed, second.allowed, third.allowed) == (True, True, False)
    assert (first.remaining, second.remaining, third.remaining) == (1, 0, 0)
    assert third.retry_after == 50


def test_a_new_minute_starts_a_new_count(clock):
    limiter = RateLimiter(1)
    assert limiter.check("alice").allowed
    assert not limiter.check("alice").allowed

    clock.now += 60

    assert limiter.check("alice").allowed


def test_each_client_has_its_own_count(clock):
    limiter = RateLimiter(1)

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
def secured_client(monkeypatch, tmp_path):
    """API with auth on (two clients) and 2 requests per minute each."""
    settings = make_settings(
        tmp_path,
        api_keys=f"alice:{ALICE_KEY},bob:{BOB_KEY}",
        rate_limit_per_minute=2,
    )
    app = build_app(settings)  # empty index: chat answers without the LLM
    monkeypatch.setattr(api.dependencies, "get_application", lambda: app)
    return TestClient(api.app)


def chat(client: TestClient, key: str | None):
    headers = {"X-API-Key": key} if key else {}
    return client.post("/api/v1/chat", json={"message": "hello there"}, headers=headers)


@pytest.mark.parametrize("key", [None, "wrong-key-0000000000"])
def test_chat_without_a_valid_key_is_401(secured_client, key):
    response = chat(secured_client, key)

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "ApiKey"


def test_chat_with_a_valid_key_is_200(secured_client):
    assert chat(secured_client, ALICE_KEY).status_code == 200


def test_third_request_in_a_minute_is_429_with_retry_after(secured_client, clock):
    statuses = [chat(secured_client, ALICE_KEY).status_code for _ in range(3)]

    assert statuses == [200, 200, 429]
    response = chat(secured_client, ALICE_KEY)
    assert response.headers["Retry-After"] == "50"


def test_bad_keys_do_not_use_up_a_clients_limit(secured_client, clock):
    # Auth runs before the limiter, so failed attempts are never counted.
    for _ in range(5):
        chat(secured_client, "wrong-key-0000000000")

    assert chat(secured_client, ALICE_KEY).status_code == 200


def test_one_clients_limit_does_not_block_another(secured_client, clock):
    for _ in range(3):
        chat(secured_client, ALICE_KEY)

    assert chat(secured_client, BOB_KEY).status_code == 200


def test_health_needs_no_key_and_is_never_limited(secured_client):
    statuses = {secured_client.get("/health").status_code for _ in range(5)}

    assert statuses == {200}
