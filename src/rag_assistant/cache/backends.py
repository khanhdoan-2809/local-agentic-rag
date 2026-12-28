"""Cached values live in Redis only, never in this process."""

from __future__ import annotations

import hashlib
import logging
import threading
from collections.abc import Callable
from typing import Any, cast

from redis import Redis
from redis.exceptions import RedisError

from rag_shared.interfaces import Cache

from .fail_fast import FailFastPool

logger = logging.getLogger(__name__)


def make_key(*parts: str) -> str:

    raw = "\x1f".join(parts).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class RedisCache:
    """
    Redis-backed cache shared by every API worker and kept across restarts.

    - namespace: key prefix, e.g. "rag:answer:v1" -> "rag:answer:v1:<key>" (see versions.py).
    - Size is limited by Redis itself (maxmemory + volatile-lru in docker-compose).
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
                "namespace": self.namespace,
                "hits": self.hits,
                "misses": self.misses,
                "errors": self.errors,
            }


def create_redis_client(redis_url: str) -> Redis:

    if not redis_url:
        raise ValueError(
            "REDIS_URL is not set, and the app needs Redis. Start it with "
            "`docker compose up -d redis` and set REDIS_URL=redis://localhost:6379/0 in .env."
        )

    # Short timeouts: a slow cache must never make a request slower than no cache.
    return Redis(
        connection_pool=FailFastPool.from_url(
            redis_url,
            socket_timeout=0.5,
            socket_connect_timeout=0.5,
        )
    )


def create_cache(
    client: Redis,
    namespace: str,
    ttl_seconds: int,
    dumps: Callable[[Any], bytes | str],
    loads: Callable[[bytes], Any],
) -> Cache | None:
    """None = this cache is off: a TTL of 0."""

    if ttl_seconds == 0:
        return None

    return RedisCache(
        client,
        namespace=namespace,
        ttl_seconds=ttl_seconds,
        dumps=dumps,
        loads=loads,
    )
