"""The ingest worker: takes jobs from the queue and runs them, one at a time.

It is the ONLY code that writes to the index, so there must be exactly one:
- INGEST_WORKER=thread (default): a thread inside the API process.
- INGEST_WORKER=external: its own process (`local-rag worker`, the `worker`
  service in Docker). Then the API only reads the index, and several API
  processes are safe.

Why exactly one: embedded Chroma supports one writing process, and
requeue_abandoned() at startup assumes no other worker is in the middle of
a job. Jobs run in order, so two ingests never race each other either.

While it runs, the worker keeps a heartbeat in the queue. `local-rag ingest`
checks it: with a worker running it queues a job instead of writing itself.
"""

from __future__ import annotations

import logging
import signal
import threading
import time

from rag_shared.observability import (
    log_fields,
    record_job_claimed,
    record_job_finished,
    start_metrics_server,
)

from ..ingestion import IngestionPipeline
from ..retrieval import IndexVersionSync
from .queue import Job, JobQueue
from .sampler import QueueStatsSampler

logger = logging.getLogger(__name__)

# Failures a human must look at go on the dead-letter list. not_found stays
# off it: the file was deleted before the job ran, and retrying cannot help.
DEAD_LETTER_OUTCOMES = frozenset({"error", "gave_up"})

# Wait after a failed read. Each one logs a stack trace.
ERROR_WAIT_SECONDS = 5.0


class IngestWorker:

    def __init__(
        self,
        queue: JobQueue,
        ingestion: IngestionPipeline,
        index_sync: IndexVersionSync,
        poll_seconds: float = 0.5,
        max_attempts: int = 3,
        heartbeat_seconds: float = 2.0,
    ) -> None:

        self.queue = queue
        self.ingestion = ingestion
        self.index_sync = index_sync

        # Simple polling: an idle worker asks the queue twice a second. A
        # blocking pop (BLMOVE) would react faster, but ingest jobs take
        # seconds to minutes, so half a second of delay changes nothing.
        self.poll_seconds = poll_seconds

        # A job that stopped the worker this many times (a "poison" job, say
        # a file that crashes the PDF parser) is failed instead of retried forever.
        self.max_attempts = max_attempts

        # Renewed this often; it lapses after 3 missed beats (a killed worker).
        self.heartbeat_seconds = heartbeat_seconds

    def run_once(self) -> Job | None:
        """Run the next job, if any. Returns it in its final state."""

        job = self.queue.claim()

        if job is None:
            return None

        # Since it was queued. For a job run again after a crash this includes
        # the first run, so the wait metric counts first attempts only.
        wait_seconds = (job.started_at or job.created_at) - job.created_at
        record_job_claimed(job.attempts, wait_seconds)

        logger.info(
            "Ingest job started",
            extra=log_fields(
                job_id=job.id,
                attempts=job.attempts,
                wait_seconds=round(wait_seconds, 2),
            ),
        )

        if job.attempts > self.max_attempts:
            job.fail(
                f"Gave up after {self.max_attempts} attempts: "
                "the worker stopped in the middle of this job each time"
            )
            outcome = "gave_up"
        else:
            outcome = self._run(job)

        self.queue.finish(job, dead_letter=outcome in DEAD_LETTER_OUTCOMES)

        # Counted only once finish() worked: if it did not (Redis down), the
        # job stays claimed and runs again, and would be counted twice.
        run_seconds = (job.finished_at or 0) - (job.started_at or 0)
        record_job_finished(outcome, None if outcome == "gave_up" else run_seconds)

        logger.info(
            "Ingest job finished",
            extra=log_fields(
                job_id=job.id,
                client=job.client,
                status=job.status,
                outcome=outcome,
                attempts=job.attempts,
                wait_seconds=round(wait_seconds, 2),
                seconds=round(run_seconds, 2),
            ),
        )

        return job

    def _run(self, job: Job) -> str:
        """Run the job and return its outcome: done, not_found or error."""

        root = self.ingestion.settings.documents_path.resolve()

        try:
            # Start from the newest index: the CLI may have ingested meanwhile.
            self.index_sync.ensure_fresh()

            summary = self.ingestion.ingest((root / job.relative_path).resolve())

            job.succeed({**summary, "indexed_chunks_total": self.ingestion.store.count()})
            return "done"

        except FileNotFoundError:
            # Deleted between submit and run.
            job.fail("Document path was not found")
            return "not_found"

        except Exception as exc:
            logger.error(
                "Ingest job failed",
                exc_info=True,
                extra=log_fields(job_id=job.id, error_type=type(exc).__name__),
            )
            # The details are in the worker log; the client gets the job ID to find them.
            job.fail(f"Ingest failed (job_id={job.id})")
            return "error"

    def _beat(self) -> None:
        try:
            self.queue.worker_heartbeat(3 * self.heartbeat_seconds)
        except Exception:
            # Redis down: run() logs that already. The mark lapses meanwhile,
            # and the CLI refuses to write while it cannot reach Redis.
            logger.debug("Could not renew the worker heartbeat", exc_info=True)

    def _beat_until(self, done: threading.Event) -> None:
        while not done.wait(self.heartbeat_seconds):
            self._beat()

    def run(self, stop: threading.Event) -> None:
        """Run jobs until stop is set. Finishes the current job before returning."""

        # The heartbeat has its own thread: a job can take minutes, and the
        # worker must not look dead meanwhile. It stops when run() RETURNS
        # (`done`), not when `stop` is set: the current job is still writing.
        done = threading.Event()
        self._beat()
        heartbeat = threading.Thread(
            target=self._beat_until, args=(done,), name="ingest-worker-heartbeat", daemon=True
        )
        heartbeat.start()

        try:
            self._run_until(stop)
        finally:
            done.set()
            heartbeat.join(timeout=5)  # so no late beat comes after the clear below
            try:
                self.queue.worker_stopped()
            except Exception:
                logger.debug("Could not clear the worker heartbeat", exc_info=True)

    def _run_until(self, stop: threading.Event) -> None:

        try:
            requeued = self.queue.requeue_abandoned()
            if requeued:
                logger.warning(
                    "Requeued jobs left unfinished by a stopped worker",
                    extra=log_fields(jobs=requeued),
                )
        except Exception:
            logger.exception("Could not check for unfinished jobs")

        logger.info("Ingest worker started")

        while not stop.is_set():
            try:
                job = self.run_once()
            except Exception:
                # Queue unreachable (Redis down): wait, then try again.
                logger.exception("Ingest worker could not read the queue")
                stop.wait(ERROR_WAIT_SECONDS)
                continue

            if job is None:
                stop.wait(self.poll_seconds)

        logger.info("Ingest worker stopped")


def run_worker_process(worker: IngestWorker, metrics_port: int = 0) -> None:
    """`local-rag worker`: run until Ctrl+C or SIGTERM (`docker stop`).

    On the signal the current job finishes first. If the process is killed
    anyway (Docker sends SIGKILL after stop_grace_period), the job stays
    claimed and the next worker start puts it back in the queue.

    metrics_port (WORKER_METRICS_PORT): serve this process's own /metrics
    there. 0 = off.
    """

    stop = threading.Event()

    def request_stop(signum: int, frame: object) -> None:
        logger.info("Stop requested: finishing the current job first")
        stop.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)

    if metrics_port:
        # The job counters live in THIS process: the API's /metrics cannot show them.
        start_metrics_server(metrics_port)
        # The queue gauges too, read from Redis like the API does. Otherwise
        # this process would serve them as 0 ("no worker", "queue unreadable"),
        # and max() over both targets would show that whenever the API is down.
        QueueStatsSampler(worker.queue).start(stop)
        logger.info("Worker metrics served", extra=log_fields(port=metrics_port))

    started = time.perf_counter()
    try:
        worker.run(stop)
    finally:
        stop.set()  # the sampler too, however run() ended
    logger.info(
        "Worker process exiting",
        extra=log_fields(uptime_seconds=round(time.perf_counter() - started)),
    )
