from __future__ import annotations

from typing import Any, Protocol

from .rate_limit import RateLimitResult


class Cache(Protocol):
    """A key-value cache (RedisCache)."""

    def get(self, key: str) -> Any | None: ...

    def get_many(self, keys: list[str]) -> list[Any | None]: ...

    def set(self, key: str, value: Any) -> None: ...

    def set_many(self, items: dict[str, Any]) -> None: ...

    def delete(self, key: str) -> None: ...


class RateLimit(Protocol):
    """Counts requests: MemoryRateLimiter, or the chat API's RateLimiter in Redis."""

    def check(self, client: str) -> RateLimitResult: ...
