from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager

from .context import add_timing
from .metrics import record_step


@contextmanager
def timed(step: str) -> Iterator[None]:
    """
    Measure a block: add it to the current request's timings (logs)
    and to the step latency histogram (metrics).

        with timed("rerank"):
            reranked = reranker.rerank(query, candidates)

    Failed steps are recorded too: a slow timeout is worth seeing.
    """

    started = time.perf_counter()

    try:
        yield
    finally:
        elapsed = time.perf_counter() - started
        add_timing(step, elapsed * 1000)
        record_step(step, elapsed)