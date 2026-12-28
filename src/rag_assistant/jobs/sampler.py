"""Reads the queue's state from Redis every few seconds and sets the metrics.

Why a thread, and not a Redis read inside GET /metrics: /metrics is
`async def`. A blocking Redis call there freezes the event loop, so /health
stalls too and Docker restarts a healthy API. Here the slow part runs in its
own thread; /metrics only reads gauges from memory.

Why from Redis, and not from the worker: when the worker dies, its own
metrics die with it, at the exact moment you need the queue depth. So the
API samples the queue too, whatever mode the worker runs in.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import asdict

from rag_shared.observability import mark_queue_unreadable, record_queue_stats

from .queue import JobQueue

logger = logging.getLogger(__name__)

# Prometheus scrapes every 15 s: sampling faster would change nothing.
SAMPLE_EVERY_SECONDS = 15.0


class QueueStatsSampler:

    def __init__(self, queue: JobQueue, every_seconds: float = SAMPLE_EVERY_SECONDS) -> None:
        self.queue = queue
        self.every_seconds = every_seconds

    def sample(self) -> None:
        try:
            record_queue_stats(**asdict(self.queue.stats()))
        except Exception:
            # Redis down: say so with rag_jobs_queue_up = 0. Without it, the
            # last values would stay and look like "all fine".
            mark_queue_unreadable()
            logger.debug("Could not read queue stats", exc_info=True)

    def run(self, stop: threading.Event) -> None:
        """Sample until stop is set (at once, then every every_seconds)."""
        while True:
            self.sample()
            if stop.wait(self.every_seconds):
                return

    def start(self, stop: threading.Event) -> threading.Thread:
        thread = threading.Thread(
            target=self.run, args=(stop,), name="queue-stats-sampler", daemon=True
        )
        thread.start()
        return thread
