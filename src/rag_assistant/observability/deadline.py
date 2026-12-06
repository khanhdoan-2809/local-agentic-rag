"""A time budget for the whole request, shared by every step inside it.

Like a context deadline in Go or gRPC: the endpoint sets it once, and each
slow call (here: the LLM) asks "how much time is left?" before it starts.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

# time.monotonic() value at which the request must stop. None = no deadline.
_deadline: ContextVar[float | None] = ContextVar("deadline", default=None)


class DeadlineExceeded(TimeoutError):
    """The request used up its time budget (REQUEST_TIMEOUT_SECONDS)."""


@contextmanager
def deadline(seconds: float) -> Iterator[None]:

    ends_at = time.monotonic() + seconds
    outer = _deadline.get()

    if outer is not None:
        ends_at = min(ends_at, outer)

    token = _deadline.set(ends_at)

    try:
        yield
    finally:
        _deadline.reset(token)


def remaining_seconds() -> float | None:

    ends_at = _deadline.get()

    if ends_at is None:
        return None

    return ends_at - time.monotonic()