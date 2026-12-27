"""Login checks kept in a cache, without a database: a stand-in counts the questions.

With real logins: test_database_integration.py. On a real Redis: test_redis_integration.py.
"""

from __future__ import annotations

import uuid
from typing import Any, cast

import pytest
from fakes import make_settings
from prometheus_client import REGISTRY
from redis import Redis
from sqlalchemy import Engine

from rag_assistant.application import Application
from rag_assistant.auth import service
from rag_assistant.auth.permissions import Principal, Role
from rag_assistant.auth.service import find_principal_cached, forget_login
from rag_assistant.auth.tokens import AccessTokens
from rag_assistant.cache import AUTH_NAMESPACE, RedisCache, TTLCache

USER_ID, SESSION_ID = uuid.uuid4(), uuid.uuid4()
ALICE = Principal(USER_ID, SESSION_ID, Role.USER)
KEY = f"chat:{SESSION_ID}"

TOKENS = AccessTokens("s" * 32, audience="chat")
TOKEN = TOKENS.create(USER_ID, SESSION_ID)
ENGINE = cast(Engine, None)  # the stand-in below never uses it


class Database:
    """Answers instead of PostgreSQL. answer=None: the login has ended."""

    def __init__(self) -> None:
        self.answer: Principal | None = ALICE
        self.questions = 0

    def find_principal(self, *_: Any) -> Principal | None:
        self.questions += 1
        return self.answer


@pytest.fixture
def database(monkeypatch) -> Database:
    database = Database()
    monkeypatch.setattr(service, "find_principal", database.find_principal)
    return database


def check(cache: TTLCache | None, token: str = TOKEN) -> Principal | None:
    return find_principal_cached(cache, ENGINE, TOKENS, token)


def test_the_database_is_asked_once(database):
    cache = TTLCache(max_size=10, ttl_seconds=30)

    assert [check(cache) for _ in range(3)] == [ALICE] * 3
    assert database.questions == 1


def test_without_a_cache_every_check_asks_the_database(database):
    assert [check(None) for _ in range(3)] == [ALICE] * 3
    assert database.questions == 3

    forget_login(None, "chat", SESSION_ID)  # must not raise


def test_the_copy_expires(database):
    now = [100.0]
    cache = TTLCache(max_size=10, ttl_seconds=30, clock=lambda: now[0])
    check(cache)
    database.answer = None

    now[0] += 29
    assert check(cache) == ALICE

    now[0] += 1
    assert check(cache) is None


def test_reading_the_copy_does_not_extend_it(database):
    # Otherwise a disabled user who keeps clicking would never be logged out.
    now = [100.0]
    cache = TTLCache(max_size=10, ttl_seconds=30, clock=lambda: now[0])
    check(cache)
    database.answer = None

    answers = []
    for _ in range(3):
        now[0] += 10
        answers.append(check(cache))

    assert answers == [ALICE, ALICE, None]


def test_a_refused_login_is_not_kept(database):
    cache = TTLCache(max_size=10, ttl_seconds=30)
    database.answer = None

    assert [check(cache) for _ in range(2)] == [None] * 2
    assert database.questions == 2


def test_a_forgotten_login_is_checked_again(database):
    cache = TTLCache(max_size=10, ttl_seconds=30)
    check(cache)
    database.answer = None

    forget_login(cache, "chat", SESSION_ID)

    assert check(cache) is None


def test_the_token_is_checked_before_the_cache(database):
    cache = TTLCache(max_size=10, ttl_seconds=30)
    check(cache)
    forged = AccessTokens("x" * 32, audience="chat").create(USER_ID, SESSION_ID)
    other_app = AccessTokens("s" * 32, audience="admin").create(USER_ID, SESSION_ID)

    assert check(cache, forged) is None
    assert check(cache, other_app) is None
    assert (cache.hits, cache.misses) == (0, 1)


def test_a_copy_of_another_user_is_not_used(database):
    cache = TTLCache(max_size=10, ttl_seconds=30)
    cache.set(KEY, Principal(uuid.uuid4(), SESSION_ID, Role.ADMIN))

    assert check(cache) == ALICE
    assert cache.get(KEY) == ALICE


# ---------- The counter behind the Grafana panel ----------


def counted() -> tuple[float, float]:
    """(hits, misses) so far. A missing series would fail here: both must start at 0."""

    hits, misses = (
        REGISTRY.get_sample_value("rag_login_checks_total", {"cache_hit": value})
        for value in ("true", "false")
    )
    assert hits is not None and misses is not None
    return hits, misses


def test_hits_and_misses_are_counted(database):
    cache = TTLCache(max_size=10, ttl_seconds=30)
    hits, misses = counted()

    for _ in range(3):
        check(cache)

    assert counted() == (hits + 2, misses + 1)


def test_a_copy_of_another_user_counts_as_a_miss(database):
    cache = TTLCache(max_size=10, ttl_seconds=30)
    cache.set(KEY, Principal(uuid.uuid4(), SESSION_ID, Role.ADMIN))
    hits, misses = counted()

    check(cache)

    assert counted() == (hits, misses + 1)


def test_nothing_is_counted_without_a_cache_or_a_valid_token(database):
    before = counted()

    check(None)
    check(TTLCache(max_size=10, ttl_seconds=30), "junk")

    assert counted() == before


# ---------- The cache itself ----------


def test_delete_in_memory():
    cache = TTLCache(max_size=10)
    cache.set("a", 1)
    cache.set("b", 2)

    cache.delete("a")
    cache.delete("never saved")

    assert cache.get_many(["a", "b"]) == [None, 2]


def test_delete_does_not_raise_when_redis_is_down():
    # The logout is already in PostgreSQL. An error here would hide that from the user.
    down = Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.2)
    cache = RedisCache(down, "test")

    cache.delete("k")

    assert cache.stats()["errors"] == 1


def test_it_is_off_unless_a_ttl_is_set(tmp_path):
    # 0 must not reach the cache: there it means "keep forever".
    off = Application(make_settings(tmp_path))
    on = Application(
        make_settings(tmp_path, redis_url="redis://127.0.0.1:1/0", auth_cache_ttl_seconds=30)
    )

    assert off.auth_cache is None
    assert isinstance(on.auth_cache, RedisCache)
    assert (on.auth_cache.namespace, on.auth_cache.ttl_seconds) == (AUTH_NAMESPACE, 30)
