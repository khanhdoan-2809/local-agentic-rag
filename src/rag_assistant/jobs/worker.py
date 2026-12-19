"""The ingest worker: takes jobs from the queue and runs them, one at a time.

It is the ONLY code that writes to the index, so there must be exactly one:
- INGEST_WORKER=thread (default): a thread inside the API process.
- INGEST_WORKER=external: its own process (`local-rag worker`, the `worker`
  service in Docker). Then the API only reads the index, and several API
  processes are safe.

Why exactly one: embedded Chroma supports one writing process, and
requeue_abandoned() at startup assumes no other worker is in the middle of
a job. Jobs run in order, so two ingests never race each other either.
"""

from __future__ import annotations

import logging
import signal
import threading
import time

from ..ingestion import IngestionPipeline
from ..observability import log_fields
from ..retrieval import IndexVersionSync
from .queue import Job, JobQueue

logger = logging.getLogger(__name__)


class IngestWorker:

    def __init__(
        self,
        queue: JobQueue,
        ingestion: IngestionPipeline,
        index_sync: IndexVersionSync,
        poll_seconds: float = 0.5,
        max_attempts: int = 3,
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

    def run_once(self) -> Job | None:
        """Run the next job, if any. Returns it in its final state."""

        job = self.queue.claim()

        if job is None:
            return None

        if job.attempts > self.max_attempts:
            job.fail(
                f"Gave up after {self.max_attempts} attempts: "
                "the worker stopped in the middle of this job each time"
            )
        else:
            self._run(job)

        self.queue.finish(job)

        logger.info(
            "Ingest job finished",
            extra=log_fields(
                job_id=job.id,
                client=job.client,
                status=job.status,
                attempts=job.attempts,
                seconds=round((job.finished_at or 0) - (job.started_at or 0), 2),
            ),
        )

        return job

    def _run(self, job: Job) -> None:

        root = self.ingestion.settings.documents_path.resolve()

        try:
            # Start from the newest index: the CLI may have ingested meanwhile.
            self.index_sync.ensure_fresh()

            summary = self.ingestion.ingest((root / job.relative_path).resolve())

            job.succeed({**summary, "indexed_chunks_total": self.ingestion.store.count()})

        except FileNotFoundError:
            # Deleted between submit and run.
            job.fail("Document path was not found")

        except Exception as exc:
            logger.error(
                "Ingest job failed",
                exc_info=True,
                extra=log_fields(job_id=job.id, error_type=type(exc).__name__),
            )
            # The details are in the worker log; the client gets the job ID to find them.
            job.fail(f"Ingest failed (job_id={job.id})")

    def run(self, stop: threading.Event) -> None:
        """Run jobs until stop is set. Finishes the current job before returning."""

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
                job = None

            if job is None:
                stop.wait(self.poll_seconds)

        logger.info("Ingest worker stopped")


def run_worker_process(worker: IngestWorker) -> None:
    """`local-rag worker`: run until Ctrl+C or SIGTERM (`docker stop`).

    On the signal the current job finishes first. If the process is killed
    anyway (Docker sends SIGKILL after stop_grace_period), the job stays
    claimed and the next worker start puts it back in the queue.
    """

    stop = threading.Event()

    def request_stop(signum: int, frame: object) -> None:
        logger.info("Stop requested: finishing the current job first")
        stop.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)

    started = time.perf_counter()
    worker.run(stop)
    logger.info(
        "Worker process exiting",
        extra=log_fields(uptime_seconds=round(time.perf_counter() - started)),
    )
