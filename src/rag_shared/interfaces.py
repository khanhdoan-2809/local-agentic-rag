from __future__ import annotations

from typing import Any, Protocol


class Cache(Protocol):
    """A key-value cache (RedisCache)."""

    def get(self, key: str) -> Any | None: ...

    def get_many(self, keys: list[str]) -> list[Any | None]: ...

    def set(self, key: str, value: Any) -> None: ...

    def set_many(self, items: dict[str, Any]) -> None: ...

    def delete(self, key: str) -> None: ...
