"""
A bulkhead: at most N chats run at once; one more is refused at once.

Why: sync endpoints run in one shared thread pool (40 threads by default).
A chat can hold its thread for minutes while the LLM works, so enough chats
at once would take every thread, and everything else (ingest, /ready) would
wait behind them. Capping chats below the pool size keeps threads free.

Refuse, don't queue (fail fast): a waiting request would still hold a
thread, and a quick 503 + Retry-After lets the client back off or go to
another server. Same idea as a bounded connection pool in front of a
database: when it is full, you get an error, not an endless wait.
"""

from __future__ import annotations

import threading


class ConcurrencyLimit:

    def __init__(self, limit: int) -> None:
        """limit = 0 means no limit."""

        self.limit = limit
        self._in_use = 0
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return self.limit > 0

    @property
    def in_use(self) -> int:
        return self._in_use

    def try_acquire(self) -> bool:
        """Take a slot if one is free. Never waits."""

        with self._lock:
            if self.enabled and self._in_use >= self.limit:
                return False

            self._in_use += 1
            return True

    def release(self) -> None:
        """Give back a slot taken with try_acquire()."""

        with self._lock:
            if self._in_use == 0:
                raise RuntimeError("release() without a matching try_acquire()")

            self._in_use -= 1
