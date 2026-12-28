"""Background jobs: ingest runs outside the HTTP request.

queue.py   - Job, and the queue in Redis, with its dead-letter list
worker.py  - IngestWorker: runs jobs one at a time (the only index writer)
sampler.py - QueueStatsSampler: reads the queue's state for the metrics
"""

from .queue import (
    DONE,
    FAILED,
    JOB_TTL_SECONDS,
    QUEUED,
    RUNNING,
    Job,
    JobQueue,
    QueueStats,
    RedisJobQueue,
)
from .sampler import QueueStatsSampler
from .worker import IngestWorker, run_worker_process

__all__ = [
    "DONE",
    "FAILED",
    "JOB_TTL_SECONDS",
    "QUEUED",
    "RUNNING",
    "IngestWorker",
    "Job",
    "JobQueue",
    "QueueStats",
    "QueueStatsSampler",
    "RedisJobQueue",
    "run_worker_process",
]
