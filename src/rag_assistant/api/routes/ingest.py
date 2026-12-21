"""POST /api/ingest: queue an ingest job for a path in data/documents."""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Response
from redis.exceptions import RedisError

from ...application import Application
from ...jobs import Job
from ...observability import log_fields
from .. import dependencies
from ..dependencies import Client
from ..schemas import IngestRequest
from .jobs import QUEUE_RETRY_AFTER_SECONDS

logger = logging.getLogger("rag_assistant.api")

# Sent with a 503 when MAX_QUEUED_JOBS jobs are already waiting. Jobs take
# seconds to minutes, so ask the client to come back a little later.
QUEUE_FULL_RETRY_AFTER_SECONDS = 30

router = APIRouter()


@router.post("/api/ingest", status_code=202)
def ingest(
    request: IngestRequest,
    client: Client,
    response: Response,
) -> dict:
    """
    Queue an ingest job and answer at once (202 Accepted).

    Indexing can take minutes, so it runs in the ingest worker, not in this
    request. Poll the Location header (GET /api/jobs/<id>) until the status
    is "done" or "failed".
    """

    application = dependencies.get_application()

    root = application.settings.documents_path.resolve()

    target = (
        root / request.relative_path
    ).resolve()

    # Checked now, not in the worker: a bad request gets its error at once
    # and never takes a place in the queue.
    if target != root and root not in target.parents:

        raise HTTPException(
            status_code=400,
            detail="Path must be inside data/documents"
        )

    if not target.exists():

        logger.warning(
            "Ingest path not found",
            extra=log_fields(client=client),
        )

        raise HTTPException(
            status_code=404,
            detail="Document path was not found"
        )

    try:
        job = _queue_ingest_job(application, client, target.relative_to(root).as_posix())

    except RedisError as exc:
        # A queue fails CLOSED: never answer 202 for a job that was not stored.
        logger.error(
            "Ingest job not queued: Redis unreachable",
            extra=log_fields(client=client, error_type=type(exc).__name__),
        )

        raise HTTPException(
            status_code=503,
            detail="Job queue unavailable. Retry shortly.",
            headers={"Retry-After": str(QUEUE_RETRY_AFTER_SECONDS)},
        ) from exc

    response.headers["Location"] = f"/api/jobs/{job.id}"

    return job.public()


def _queue_ingest_job(application: Application, client: str, relative_path: str) -> Job:
    """The job that will handle this request: a waiting one, or a new one."""

    queue = application.job_queue

    # Deduplication ("coalescing"): the same client already has a job for this
    # path that has not started. It will read the files when it starts, so it
    # covers this request too. Checked BEFORE the size limit: joining a job
    # takes no new place in the queue.
    waiting = queue.find_queued(client, relative_path)

    if waiting is not None:
        logger.info(
            "Ingest request joined a waiting job",
            extra=log_fields(client=client, job_id=waiting.id, path=relative_path),
        )
        return waiting

    # Backpressure: a bounded queue. 503 (the system is full), not 429 (that
    # is the per-client rate limit). The check and the submit are two steps,
    # so a burst of requests can pass the limit by a few: a soft limit.
    limit = application.settings.max_queued_jobs

    if limit and queue.queued_count() >= limit:
        logger.warning(
            "Ingest job refused: queue full",
            extra=log_fields(client=client, limit=limit),
        )
        raise HTTPException(
            status_code=503,
            detail="Too many ingest jobs waiting. Retry later.",
            headers={"Retry-After": str(QUEUE_FULL_RETRY_AFTER_SECONDS)},
        )

    job = Job.new(client, relative_path)
    queue.submit(job)

    logger.info(
        "Ingest job queued",
        extra=log_fields(client=client, job_id=job.id, path=relative_path),
    )

    return job
