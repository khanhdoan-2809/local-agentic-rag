"""Requests per client and clock minute.

The chat API counts in Redis (rag_assistant/security/rate_limit.py). The admin API
has no Redis and is one process, so it counts in memory.
"""

from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass
from threading import Lock

WINDOW_SECONDS = 60


@dataclass(frozen=True, slots=True)
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    retry_after: int  # seconds until the current window ends


def current_window() -> tuple[int, int]:
    """Its number, and the seconds until it ends."""

    now = time.time()

    return int(now // WINDOW_SECONDS), max(1, WINDOW_SECONDS - int(now % WINDOW_SECONDS))


NO_LIMIT = RateLimitResult(allowed=True, limit=0, remaining=0, retry_after=0)


def judge(count: int, limit: int, retry_after: int) -> RateLimitResult:
    return RateLimitResult(
        allowed=count <= limit,
        limit=limit,
        remaining=max(0, limit - count),
        retry_after=retry_after,
    )


class MemoryRateLimiter:
    """0 = no limit, as for the one in Redis."""

    def __init__(self, limit_per_minute: int) -> None:
        self.limit = limit_per_minute
        self._window = 0
        self._counts: Counter[str] = Counter()
        self._lock = Lock()

    def check(self, client: str) -> RateLimitResult:
        if self.limit <= 0:
            return NO_LIMIT

        window, retry_after = current_window()

        with self._lock:
            if window != self._window:
                self._window = window
                self._counts.clear()

            self._counts[client] += 1
            count = self._counts[client]

        return judge(count, self.limit, retry_after)
