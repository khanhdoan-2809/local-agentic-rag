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

from ..observability import record_job_dropped

logger = logging.getLogger(__name__)

# How long a FINISHED job's status stays readable. Unfinished jobs have no
# TTL: Redis (volatile-lru) evicts only keys with one, and a queued job whose
# record was evicted would be dropped without a trace.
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


@dataclass(frozen=True)
class QueueStats:
    """The queue's state at one moment, for the metrics sampler and the CLI."""

    queued: int
    running: int
    # Failed jobs a human should look at (the dead-letter list).
    dead_letter: int
    # Age of the next job to run. 0 when the queue is empty.
    oldest_wait_seconds: float
    # How long the running job has been running. 0 when idle. A hung job
    # shows here: the heartbeat (its own thread) keeps beating meanwhile.
    current_run_seconds: float
    worker_alive: bool


def _oldest_wait(job: Job | None, now: float) -> float:
    return max(0.0, now - job.created_at) if job is not None else 0.0


def _longest_run(jobs: list[Job], now: float) -> float:
    return max(
        (now - job.started_at for job in jobs if job.started_at is not None),
        default=0.0,
    )


class JobQueue(Protocol):
    """First in, first out. One worker takes jobs; the API submits and reads them."""

    def submit(self, job: Job) -> None:
        """Store the job and put it at the back of the queue."""
        ...

    def claim(self) -> Job | None:
        """Take the next job, already marked running. None when the queue is empty."""
        ...

    def finish(self, job: Job, dead_letter: bool = False) -> None:
        """Save the job's final state (done or failed).

        dead_letter=True also lists it as a failure a human must look at, in
        the same atomic step, so the record and the list never disagree."""
        ...

    def get(self, job_id: str) -> Job | None:
        ...

    def stats(self) -> QueueStats:
        ...

    def dead_letters(self, limit: int = 50) -> list[Job]:
        """Failed jobs a human should look at, newest first. A job whose record
        already expired is left out."""
        ...

    def retry_dead_letter(self, job_id: str) -> Job | None:
        """Queue a NEW job for the same client and path, and take the old one
        off the dead-letter list (it stays `failed`, as history). None when
        the ID is not on the list."""
        ...

    def queued_count(self) -> int:
        """Jobs waiting (not the one running). For the queue's size limit."""
        ...

    def find_queued(self, client: str, relative_path: str) -> Job | None:
        """A job of this client for this path that is still WAITING, if any.

        A waiting job has not read the files yet, so it also covers a new
        request for the same path. A running one may have read them before
        the change that request is about, so it is never returned."""
        ...

    def requeue_abandoned(self) -> int:
        """Put back jobs a worker claimed but never finished (it crashed or was
        killed). Call when the ONLY worker starts: any job still claimed then
        belongs to a worker that is gone. Returns how many were put back."""
        ...

    # Worker heartbeat: lets other processes (the CLI) see that a worker is
    # running, so they hand it their ingest instead of writing the index too.

    def worker_heartbeat(self, ttl_seconds: float) -> None:
        """Mark a worker as running for the next ttl_seconds. The worker repeats
        it more often than that, so the mark only lapses when the worker is gone."""
        ...

    def worker_stopped(self) -> None:
        """Clear the mark at once (clean stop), instead of waiting for it to lapse."""
        ...

    def worker_alive(self) -> bool:
        ...


class MemoryJobQueue:
    """In-process queue. Jobs are lost when the process stops: local use only."""

    def __init__(self, ttl_seconds: int = JOB_TTL_SECONDS) -> None:
        self._jobs: dict[str, Job] = {}
        self._queue: deque[str] = deque()
        self._claimed: list[str] = []
        # Dead-letter list: job ID -> when it failed.
        self._dead: dict[str, float] = {}
        self._worker_alive_until = 0.0
        self.ttl_seconds = ttl_seconds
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

    def finish(self, job: Job, dead_letter: bool = False) -> None:
        with self._lock:
            self._jobs[job.id] = replace(job)
            self._claimed.remove(job.id)

            now = time.time()
            if dead_letter:
                self._dead[job.id] = job.finished_at or now

            # Same rule as Redis: an entry leaves when its job would expire.
            cutoff = now - self.ttl_seconds
            self._dead = {job_id: at for job_id, at in self._dead.items() if at > cutoff}

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return replace(job) if job else None

    def stats(self) -> QueueStats:
        now = time.time()
        alive = self.worker_alive()

        with self._lock:
            oldest = self._jobs[self._queue[0]] if self._queue else None
            return QueueStats(
                queued=len(self._queue),
                running=len(self._claimed),
                dead_letter=len(self._dead),
                oldest_wait_seconds=_oldest_wait(oldest, now),
                current_run_seconds=_longest_run([self._jobs[i] for i in self._claimed], now),
                worker_alive=alive,
            )

    def dead_letters(self, limit: int = 50) -> list[Job]:
        with self._lock:
            newest_first = sorted(self._dead, key=self._dead.__getitem__, reverse=True)
            return [replace(self._jobs[job_id]) for job_id in newest_first[:limit]]

    def retry_dead_letter(self, job_id: str) -> Job | None:
        with self._lock:
            if self._dead.pop(job_id, None) is None:
                return None

            old = self._jobs[job_id]
            job = Job.new(old.client, old.relative_path)
            self._jobs[job.id] = job
            self._queue.append(job.id)
            return replace(job)

    def queued_count(self) -> int:
        with self._lock:
            return len(self._queue)

    def find_queued(self, client: str, relative_path: str) -> Job | None:
        with self._lock:
            for job_id in self._queue:
                job = self._jobs[job_id]
                if job.client == client and job.relative_path == relative_path:
                    return replace(job)
            return None

    def requeue_abandoned(self) -> int:
        with self._lock:
            abandoned = self._claimed
            self._claimed = []

            # To the FRONT: they were first in line already.
            for job_id in reversed(abandoned):
                self._jobs[job_id].status = QUEUED
                self._queue.appendleft(job_id)

            return len(abandoned)

    def worker_heartbeat(self, ttl_seconds: float) -> None:
        with self._lock:
            self._worker_alive_until = time.monotonic() + ttl_seconds

    def worker_stopped(self) -> None:
        with self._lock:
            self._worker_alive_until = 0.0

    def worker_alive(self) -> bool:
        with self._lock:
            return time.monotonic() < self._worker_alive_until


class RedisJobQueue:
    """
    Keys (namespace "rag:jobs"):

        rag:jobs:queue        list of job IDs waiting   (LPUSH in, taken from the right)
        rag:jobs:claimed      list of job IDs a worker is running
        rag:jobs:job:<id>     the job as JSON. No TTL until it finishes, then
                              it expires after JOB_TTL_SECONDS
        rag:jobs:worker       set while a worker runs (short TTL, renewed)
        rag:jobs:failed       dead-letter list: sorted set of failed job IDs,
                              scored by when they failed. Only an index: the
                              records stay in rag:jobs:job:<id>. An entry
                              leaves when its record expires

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
        self.worker_key = f"{namespace}:worker"
        self.failed_key = f"{namespace}:failed"
        self.ttl_seconds = ttl_seconds

    def _job_key(self, job_id: str) -> str:
        return f"{self.job_prefix}:{job_id}"

    def _get_many(self, raw_ids: list[bytes]) -> list[Job | None]:
        """One MGET for many records, in the same order. None for a missing one."""
        if not raw_ids:
            return []

        records = cast(
            "list[bytes | None]",
            self.redis.mget([self._job_key(raw_id.decode()) for raw_id in raw_ids]),
        )
        return [Job.from_json(raw) if raw is not None else None for raw in records]

    def submit(self, job: Job) -> None:
        pipe = self.redis.pipeline()  # MULTI/EXEC: both or neither
        pipe.set(self._job_key(job.id), job.to_json())  # no TTL: see JOB_TTL_SECONDS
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
            record_job_dropped()  # silent data loss otherwise: should stay 0
            self.redis.lrem(self.claimed_key, 1, job_id)
            return None

        job.start()
        self.redis.set(self._job_key(job.id), job.to_json())
        return job

    def finish(self, job: Job, dead_letter: bool = False) -> None:
        now = time.time()
        pipe = self.redis.pipeline()  # MULTI/EXEC: record and dead-letter list agree
        pipe.set(self._job_key(job.id), job.to_json(), ex=self.ttl_seconds)
        pipe.lrem(self.claimed_key, 1, job.id)

        if dead_letter:
            pipe.zadd(self.failed_key, {job.id: job.finished_at or now})

        # Entries leave with their records: anything older has expired.
        pipe.zremrangebyscore(self.failed_key, 0, now - self.ttl_seconds)
        pipe.execute()

    def get(self, job_id: str) -> Job | None:
        raw = cast("bytes | None", self.redis.get(self._job_key(job_id)))
        return Job.from_json(raw) if raw is not None else None

    def stats(self) -> QueueStats:
        # One MULTI (a consistent snapshot), then one MGET for the records.
        pipe = self.redis.pipeline()
        pipe.llen(self.queue_key)
        pipe.lrange(self.claimed_key, 0, -1)
        pipe.zcard(self.failed_key)
        pipe.lindex(self.queue_key, -1)  # claim() takes from the right: the oldest
        pipe.exists(self.worker_key)
        queued, claimed_ids, dead_letter, oldest_id, alive = pipe.execute()

        claimed_ids = cast("list[bytes]", claimed_ids)
        records = self._get_many([*claimed_ids, *([oldest_id] if oldest_id else [])])
        running_jobs = [job for job in records[: len(claimed_ids)] if job is not None]
        oldest = records[-1] if oldest_id else None
        now = time.time()

        return QueueStats(
            queued=int(queued),
            running=len(claimed_ids),
            dead_letter=int(dead_letter),
            oldest_wait_seconds=_oldest_wait(oldest, now),
            current_run_seconds=_longest_run(running_jobs, now),
            worker_alive=bool(alive),
        )

    def dead_letters(self, limit: int = 50) -> list[Job]:
        ids = cast("list[bytes]", self.redis.zrevrange(self.failed_key, 0, limit - 1))
        return [job for job in self._get_many(ids) if job is not None]

    def retry_dead_letter(self, job_id: str) -> Job | None:
        if self.redis.zscore(self.failed_key, job_id) is None:
            return None

        old = self.get(job_id)
        if old is None:  # expired: nothing to retry
            self.redis.zrem(self.failed_key, job_id)
            return None

        job = Job.new(old.client, old.relative_path)
        pipe = self.redis.pipeline()  # the new job and the list change together
        pipe.set(self._job_key(job.id), job.to_json())  # no TTL: see JOB_TTL_SECONDS
        pipe.lpush(self.queue_key, job.id)
        pipe.zrem(self.failed_key, job_id)
        pipe.execute()
        return job

    def queued_count(self) -> int:
        return int(cast("int", self.redis.llen(self.queue_key)))

    def find_queued(self, client: str, relative_path: str) -> Job | None:
        # The queue is short (it has a size limit), so reading it all is cheap:
        # one LRANGE, then one MGET for the records.
        ids = cast("list[bytes]", self.redis.lrange(self.queue_key, 0, -1))
        if not ids:
            return None

        records = cast(
            "list[bytes | None]",
            self.redis.mget([self._job_key(raw_id.decode()) for raw_id in ids]),
        )

        for raw in records:
            if raw is None:
                continue
            job = Job.from_json(raw)
            if job.status == QUEUED and job.client == client and job.relative_path == relative_path:
                return job

        return None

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
                self.redis.set(self._job_key(job.id), job.to_json())

            count += 1

        return count

    def worker_heartbeat(self, ttl_seconds: float) -> None:
        # A TTL, not a flag: a worker that is killed cannot clear it, so it
        # must lapse by itself.
        self.redis.set(self.worker_key, "1", px=max(1, int(ttl_seconds * 1000)))

    def worker_stopped(self) -> None:
        self.redis.delete(self.worker_key)

    def worker_alive(self) -> bool:
        return bool(self.redis.exists(self.worker_key))


def create_job_queue(redis: Redis | None) -> JobQueue:
    """Redis when there is one (shared by the API and the worker), else memory."""
    return RedisJobQueue(redis) if redis is not None else MemoryJobQueue()
