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

        with self._lock:
            if self.enabled and self._in_use >= self.limit:
                return False

            self._in_use += 1
            return True

    def release(self) -> None:

        with self._lock:
            if self._in_use == 0:
                raise RuntimeError("release() without a matching try_acquire()")

            self._in_use -= 1
