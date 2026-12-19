"""Background jobs: ingest runs outside the HTTP request.

queue.py  - Job, and the queue (in memory or in Redis)
worker.py - IngestWorker: runs jobs one at a time (the only index writer)
"""

from .queue import (
    DONE,
    FAILED,
    JOB_TTL_SECONDS,
    QUEUED,
    RUNNING,
    Job,
    JobQueue,
    MemoryJobQueue,
    RedisJobQueue,
    create_job_queue,
)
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
    "MemoryJobQueue",
    "RedisJobQueue",
    "create_job_queue",
    "run_worker_process",
]
