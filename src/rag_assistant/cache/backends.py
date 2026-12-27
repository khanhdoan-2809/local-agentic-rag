"""Where cached values live: in process memory or in Redis.

Both backends satisfy the Cache protocol (interfaces.py):
get, get_many, set, set_many, delete, stats.
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any, cast

from redis import Redis
from redis.exceptions import RedisError

from ..interfaces import Cache
from .fail_fast import FailFastPool

logger = logging.getLogger(__name__)


def make_key(*parts: str) -> str:

    raw = "\x1f".join(parts).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class TTLCache:
    """
    Thread-safe in-memory LRU cache with an optional time-to-live.

    Used when REDIS_URL is empty (tests, quick local runs).
    - max_size: oldest-used entries are evicted first, so memory stays bounded.
    - ttl_seconds: entries expire after this many seconds (0 = never expire).
    """

    def __init__(
        self,
        max_size: int,
        ttl_seconds: int = 0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:

        if max_size < 1:
            raise ValueError("max_size must be >= 1")

        self.max_size = max_size
        self.ttl_seconds = ttl_seconds
        self._clock = clock
        self._data: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def get(self, key: str) -> Any | None:

        with self._lock:

            item = self._data.get(key)

            if item is None:
                self.misses += 1
                return None

            expires_at, value = item

            if expires_at and self._clock() >= expires_at:
                del self._data[key]
                self.misses += 1
                return None

            self._data.move_to_end(key)
            self.hits += 1
            return value

    def get_many(self, keys: list[str]) -> list[Any | None]:

        return [self.get(key) for key in keys]

    def set(self, key: str, value: Any) -> None:

        expires_at = (
            self._clock() + self.ttl_seconds
            if self.ttl_seconds > 0
            else 0.0
        )

        with self._lock:

            self._data[key] = (expires_at, value)
            self._data.move_to_end(key)

            while len(self._data) > self.max_size:
                self._data.popitem(last=False)

    def set_many(self, items: dict[str, Any]) -> None:

        for key, value in items.items():
            self.set(key, value)

    def delete(self, key: str) -> None:

        with self._lock:
            self._data.pop(key, None)

    def stats(self) -> dict[str, Any]:

        with self._lock:
            return {
                "backend": "memory",
                "size": len(self._data),
                "hits": self.hits,
                "misses": self.misses,
            }


class RedisCache:
    """
    Redis-backed cache shared by every API worker and kept across restarts.

    - namespace: key prefix, e.g. "rag:answer:v1" -> "rag:answer:v1:<key>" (see versions.py).
    - Size is limited by Redis itself (maxmemory + allkeys-lru in docker-compose).
    - dumps/loads turn Python values into bytes and back. We use JSON and raw
      float32 bytes, never pickle: unpickling data from a shared store can run code.
    - Fails open: if Redis is down, reads are misses and writes are skipped,
      so a cache outage makes the app slower, never broken.
    """

    def __init__(
        self,
        client: Redis,
        namespace: str,
        ttl_seconds: int = 0,
        dumps: Callable[[Any], bytes | str] = lambda value: value,
        loads: Callable[[bytes], Any] = lambda raw: raw,
    ) -> None:

        self.client = client
        self.namespace = namespace
        self.ttl_seconds = ttl_seconds
        self._dumps = dumps
        self._loads = loads
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0
        self.errors = 0

    def _key(self, key: str) -> str:

        return f"{self.namespace}:{key}"

    def _count(self, hits: int, misses: int, errors: int = 0) -> None:

        with self._lock:
            self.hits += hits
            self.misses += misses
            self.errors += errors

    def get(self, key: str) -> Any | None:

        return self.get_many([key])[0]

    def get_many(self, keys: list[str]) -> list[Any | None]:

        if not keys:
            return []

        try:
            # One round trip for the whole batch (MGET). redis-py types the
            # result as "maybe awaitable" (its sync and async clients share
            # stubs); this sync client always returns a list.
            raw_values = cast(
                "list[bytes | None]",
                self.client.mget([self._key(key) for key in keys]),
            )

        except RedisError as exc:
            logger.warning("Redis read failed, treating as cache miss: %s", exc)
            self._count(0, len(keys), errors=1)
            return [None] * len(keys)

        values: list[Any | None] = []

        for raw in raw_values:

            if raw is None:
                values.append(None)
                continue

            try:
                values.append(self._loads(raw))
            except (ValueError, TypeError, KeyError) as exc:
                # Corrupt or old-format entry: ignore it, it will be rewritten.
                logger.warning("Ignoring unreadable cache entry: %s", exc)
                values.append(None)

        hits = sum(value is not None for value in values)
        self._count(hits, len(values) - hits)
        return values

    def set(self, key: str, value: Any) -> None:

        self.set_many({key: value})

    def set_many(self, items: dict[str, Any]) -> None:

        if not items:
            return

        try:
            # Pipeline = send all commands in one round trip.
            pipe = self.client.pipeline(transaction=False)

            for key, value in items.items():
                pipe.set(
                    self._key(key),
                    self._dumps(value),
                    ex=self.ttl_seconds or None,
                )

            pipe.execute()

        except RedisError as exc:
            logger.warning("Redis write failed, value not cached: %s", exc)
            self._count(0, 0, errors=1)

    def delete(self, key: str) -> None:

        try:
            self.client.delete(self._key(key))

        except RedisError as exc:
            logger.warning("Redis delete failed, value stays until its TTL ends: %s", exc)
            self._count(0, 0, errors=1)

    def stats(self) -> dict[str, Any]:

        with self._lock:
            return {
                "backend": "redis",
                "namespace": self.namespace,
                "hits": self.hits,
                "misses": self.misses,
                "errors": self.errors,
            }


def create_redis_client(redis_url: str) -> Redis | None:
    """None when REDIS_URL is empty, so the app falls back to in-memory caches."""

    if not redis_url:
        return None

    # Short timeouts: a slow cache must never make a request slower than no cache.
    return Redis(
        connection_pool=FailFastPool.from_url(
            redis_url,
            socket_timeout=0.5,
            socket_connect_timeout=0.5,
        )
    )


def create_cache(
    client: Redis | None,
    namespace: str,
    max_size: int,
    ttl_seconds: int,
    dumps: Callable[[Any], bytes | str],
    loads: Callable[[bytes], Any],
) -> Cache:

    if client is None:
        return TTLCache(max_size=max_size, ttl_seconds=ttl_seconds)

    return RedisCache(
        client,
        namespace=namespace,
        ttl_seconds=ttl_seconds,
        dumps=dumps,
        loads=loads,
    )