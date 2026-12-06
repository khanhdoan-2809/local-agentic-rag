from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager

from .context import add_timing


@contextmanager
def timed(step: str) -> Iterator[None]:
    """
    Measure a block and add it to the current request's timings.

        with timed("rerank"):
            reranked = reranker.rerank(query, candidates)

    Failed steps are recorded too: a slow timeout is worth seeing.
    """

    started = time.perf_counter()

    try:
        yield
    finally:
        add_timing(step, (time.perf_counter() - started) * 1000)