"""The circuit breaker in front of Redis. A fake connection plays the server."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

import pytest
from redis import Connection, SSLConnection
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

from rag_assistant.cache import RedisCache, create_redis_client
from rag_assistant.cache.fail_fast import FailFastPool

DOWN = RedisConnectionError("Error -3 connecting to redis:6379. Temporary failure in name resolution.")


class Server:
    """What the next connects do: raise `error`, or work when it is None."""

    def __init__(self) -> None:
        self.error: Exception | None = DOWN
        self.connects = 0
        self.before_connect: Callable[[], object] = lambda: None

    def pool(self, retry_seconds: float) -> FailFastPool:
        server = self

        class FakeConnection(Connection):
            def connect(self) -> None:
                server.connects += 1
                server.before_connect()
                if server.error:
                    raise server.error

            def can_read(self, timeout: float = 0) -> bool:
                return False

        return FailFastPool(connection_class=FakeConnection, retry_seconds=retry_seconds)


@pytest.fixture
def server() -> Server:
    return Server()


def fails(pool: FailFastPool) -> bool:
    try:
        pool.get_connection()
    except (RedisConnectionError, RedisTimeoutError):
        return True
    return False


def wait_until(condition: Callable[[], bool], seconds: float = 5) -> None:
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "Nothing changed in time"
        time.sleep(0.005)


@pytest.mark.parametrize("error", [DOWN, RedisTimeoutError("Timeout connecting to server")])
def test_only_the_first_command_tries_a_dead_redis(server, error):
    server.error = error
    pool = server.pool(retry_seconds=60)

    assert all(fails(pool) for _ in range(5))
    assert server.connects == 1


def test_redis_is_used_again_when_it_answers(server):
    pool = server.pool(retry_seconds=0.01)
    assert fails(pool)

    server.error = None

    wait_until(lambda: not fails(pool))


def test_no_command_waits_for_the_retry(server):
    pool = server.pool(retry_seconds=0.01)
    assert fails(pool)
    lookup_ends = threading.Event()
    server.before_connect = lambda: lookup_ends.wait(10)  # the slow name lookup
    wait_until(lambda: server.connects == 2)

    started = time.perf_counter()
    assert fails(pool)
    assert time.perf_counter() - started < 1

    lookup_ends.set()


def test_many_failures_at_once_start_one_retry_thread(server, monkeypatch):
    retries = []
    monkeypatch.setattr(FailFastPool, "_wait_for_redis", lambda self: retries.append(self))
    pool = server.pool(retry_seconds=60)
    all_connecting = threading.Barrier(10)
    server.before_connect = lambda: all_connecting.wait(5)

    threads = [threading.Thread(target=fails, args=(pool,)) for _ in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert server.connects == 10
    wait_until(lambda: len(retries) > 0)
    assert len(retries) == 1


def test_an_unexpected_error_does_not_end_the_retries(server):
    # The thread would be gone, and Redis skipped until the next restart.
    pool = server.pool(retry_seconds=0.01)
    assert fails(pool)
    server.error = ValueError("a bug")
    wait_until(lambda: server.connects >= 3)

    server.error = None

    wait_until(lambda: not fails(pool))


# ---------- The app's client ----------


def test_the_app_uses_it_with_its_timeouts():
    client = create_redis_client("redis://127.0.0.1:1/0")

    assert client is not None
    assert isinstance(client.connection_pool, FailFastPool)
    assert client.connection_pool.connection_kwargs["socket_timeout"] == 0.5
    assert client.connection_pool.connection_kwargs["socket_connect_timeout"] == 0.5


def test_an_encrypted_url_stays_encrypted():
    client = create_redis_client("rediss://127.0.0.1:1/0")

    assert client is not None
    assert client.connection_pool.connection_class is SSLConnection


def test_a_cache_still_fails_open(caplog):
    client = create_redis_client("redis://127.0.0.1:1/0")
    assert client is not None
    cache = RedisCache(client, "test")

    assert cache.get("k") is None
    cache.set("k", "v")
    cache.delete("k")

    assert cache.stats()["errors"] == 3
    assert [record.message for record in caplog.records].count(
        "Redis is down: skipping it until it answers"
    ) == 1
