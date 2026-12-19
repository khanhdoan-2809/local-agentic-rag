"""A job queue for ingest: the HTTP request records the job; a worker runs it.

Ingest can take minutes (it embeds every new chunk). Done inside the HTTP
request, the client waits minutes, a proxy may time out first, a server
thread is held the whole time, and every API process could write to the
same Chroma folder at once.

So the work is split in two, like orders in a restaurant: the API takes the
order (202 Accepted + a job ID) and returns at once; one worker cooks the
orders one at a time; the client asks GET /api/jobs/<id> until it is done.

Two backends with the same behaviour:
- MemoryJobQueue: inside this process (tests, local runs without Redis).
- RedisJobQueue: in Redis, so jobs survive an API restart and a separate
  worker process can take them.

Unlike the caches, the queue fails CLOSED: with Redis down the API refuses
the job (503) rather than accept a job it cannot keep.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections import deque
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Protocol, cast

from redis import Redis

logger = logging.getLogger(__name__)

# How long a finished (or forgotten) job's status stays readable.
JOB_TTL_SECONDS = 7 * 24 * 3600

QUEUED = "queued"
RUNNING = "running"
DONE = "done"
FAILED = "failed"


@dataclass
class Job:
    id: str
    client: str
    relative_path: str
    status: str = QUEUED
    # How many times a worker started it. More than 1 means a worker stopped
    # in the middle of it before (crash, deploy) and it was run again.
    attempts: int = 0
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    result: dict[str, int] | None = None
    error: str | None = None

    @classmethod
    def new(cls, client: str, relative_path: str) -> Job:
        return cls(id=uuid.uuid4().hex, client=client, relative_path=relative_path)

    def start(self) -> None:
        self.status = RUNNING
        self.attempts += 1
        self.started_at = time.time()

    def succeed(self, result: dict[str, int]) -> None:
        self.status = DONE
        self.result = result
        self.finished_at = time.time()

    def fail(self, error: str) -> None:
        self.status = FAILED
        self.error = error
        self.finished_at = time.time()

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, raw: str | bytes) -> Job:
        return cls(**json.loads(raw))

    def public(self) -> dict[str, Any]:
        """What the API returns: everything except who submitted it."""
        data = asdict(self)
        del data["client"]
        return data


class JobQueue(Protocol):
    """First in, first out. One worker takes jobs; the API submits and reads them."""

    def submit(self, job: Job) -> None:
        """Store the job and put it at the back of the queue."""
        ...

    def claim(self) -> Job | None:
        """Take the next job, already marked running. None when the queue is empty."""
        ...

    def finish(self, job: Job) -> None:
        """Save the job's final state (done or failed)."""
        ...

    def get(self, job_id: str) -> Job | None:
        ...

    def requeue_abandoned(self) -> int:
        """Put back jobs a worker claimed but never finished (it crashed or was
        killed). Call when the ONLY worker starts: any job still claimed then
        belongs to a worker that is gone. Returns how many were put back."""
        ...


class MemoryJobQueue:
    """In-process queue. Jobs are lost when the process stops: local use only."""

    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._queue: deque[str] = deque()
        self._claimed: list[str] = []
        self._lock = threading.Lock()

    # Callers get copies, as with Redis: changing a Job they hold changes
    # nothing until they hand it back with finish().

    def submit(self, job: Job) -> None:
        with self._lock:
            self._jobs[job.id] = replace(job)
            self._queue.append(job.id)

    def claim(self) -> Job | None:
        with self._lock:
            if not self._queue:
                return None

            job_id = self._queue.popleft()
            self._claimed.append(job_id)
            self._jobs[job_id].start()
            return replace(self._jobs[job_id])

    def finish(self, job: Job) -> None:
        with self._lock:
            self._jobs[job.id] = replace(job)
            self._claimed.remove(job.id)

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return replace(job) if job else None

    def requeue_abandoned(self) -> int:
        with self._lock:
            abandoned = self._claimed
            self._claimed = []

            # To the FRONT: they were first in line already.
            for job_id in reversed(abandoned):
                self._jobs[job_id].status = QUEUED
                self._queue.appendleft(job_id)

            return len(abandoned)


class RedisJobQueue:
    """
    Three kinds of keys (namespace "rag:jobs"):

        rag:jobs:queue        list of job IDs waiting   (LPUSH in, taken from the right)
        rag:jobs:claimed      list of job IDs a worker is running
        rag:jobs:job:<id>     the job as JSON, expires after JOB_TTL_SECONDS

    claim() uses LMOVE: in ONE atomic step the ID leaves the queue and enters
    the claimed list. A worker that dies mid-job leaves its ID in the claimed
    list instead of losing it, and requeue_abandoned() puts it back. So a job
    runs AT LEAST once, maybe twice, never zero times. That is safe because
    ingest is idempotent: unchanged chunks are skipped, and the same chunk
    always gets the same ID.
    """

    def __init__(
        self,
        redis: Redis,
        namespace: str = "rag:jobs",
        ttl_seconds: int = JOB_TTL_SECONDS,
    ) -> None:

        self.redis = redis
        self.queue_key = f"{namespace}:queue"
        self.claimed_key = f"{namespace}:claimed"
        self.job_prefix = f"{namespace}:job"
        self.ttl_seconds = ttl_seconds

    def _job_key(self, job_id: str) -> str:
        return f"{self.job_prefix}:{job_id}"

    def submit(self, job: Job) -> None:
        pipe = self.redis.pipeline()  # MULTI/EXEC: both or neither
        pipe.set(self._job_key(job.id), job.to_json(), ex=self.ttl_seconds)
        pipe.lpush(self.queue_key, job.id)
        pipe.execute()

    def claim(self) -> Job | None:
        raw_id = cast(
            "bytes | None",
            self.redis.lmove(self.queue_key, self.claimed_key, "RIGHT", "LEFT"),
        )

        if raw_id is None:
            return None

        job_id = raw_id.decode()
        job = self.get(job_id)

        if job is None:
            # Its record expired or was evicted: nothing left to run.
            logger.warning("Dropping queued job with no record: %s", job_id)
            self.redis.lrem(self.claimed_key, 1, job_id)
            return None

        job.start()
        self.redis.set(self._job_key(job.id), job.to_json(), ex=self.ttl_seconds)
        return job

    def finish(self, job: Job) -> None:
        pipe = self.redis.pipeline()
        pipe.set(self._job_key(job.id), job.to_json(), ex=self.ttl_seconds)
        pipe.lrem(self.claimed_key, 1, job.id)
        pipe.execute()

    def get(self, job_id: str) -> Job | None:
        raw = cast("bytes | None", self.redis.get(self._job_key(job_id)))
        return Job.from_json(raw) if raw is not None else None

    def requeue_abandoned(self) -> int:
        count = 0

        # RIGHT -> RIGHT: back to the end that claim() takes from (the front of the line).
        while (
            raw_id := cast(
                "bytes | None",
                self.redis.lmove(self.claimed_key, self.queue_key, "RIGHT", "RIGHT"),
            )
        ) is not None:
            job = self.get(raw_id.decode())

            if job is not None:
                job.status = QUEUED
                self.redis.set(self._job_key(job.id), job.to_json(), ex=self.ttl_seconds)

            count += 1

        return count


def create_job_queue(redis: Redis | None) -> JobQueue:
    """Redis when there is one (shared by the API and the worker), else memory."""
    return RedisJobQueue(redis) if redis is not None else MemoryJobQueue()
