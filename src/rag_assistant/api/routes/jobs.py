"""GET /jobs/{job_id}: the status of an ingest job. And what the queue's routes share."""

from __future__ import annotations

import logging
import re

from fastapi import APIRouter
from redis.exceptions import RedisError

from rag_shared.api.errors import ApiError, ErrorCode, error_responses
from rag_shared.observability import log_fields

from ...application import Application
from .. import dependencies
from ..dependencies import Authenticated
from ..schemas import JobResponse

logger = logging.getLogger("rag_assistant.api")

# Sent with a 503 when the job queue (Redis) is unreachable.
QUEUE_RETRY_AFTER_SECONDS = 10

# Sent with a 503 when MAX_QUEUED_JOBS jobs are already waiting. Jobs take
# seconds to minutes, so ask the client to come back a little later.
QUEUE_FULL_RETRY_AFTER_SECONDS = 30

# Job IDs are uuid4().hex. Anything else cannot be a job: 404 without a lookup.
JOB_ID = re.compile(r"[0-9a-f]{32}")

router = APIRouter()


def queue_unavailable() -> ApiError:
    return ApiError(
        status_code=503,
        code=ErrorCode.QUEUE_UNAVAILABLE,
        detail="Job queue unavailable. Retry shortly.",
        headers={"Retry-After": str(QUEUE_RETRY_AFTER_SECONDS)},
    )


def refuse_if_queue_full(application: Application, client: str) -> None:
    """Backpressure: a bounded queue. 503 (the system is full), not 429 (that
    is the per-client rate limit). The check and the submit are two steps, so
    a burst of requests can pass the limit by a few: a soft limit."""

    limit = application.settings.max_queued_jobs

    if limit and application.job_queue.queued_count() >= limit:
        logger.warning(
            "Ingest job refused: queue full",
            extra=log_fields(client=client, limit=limit),
        )
        raise ApiError(
            status_code=503,
            code=ErrorCode.QUEUE_FULL,
            detail="Too many ingest jobs waiting. Retry later.",
            headers={"Retry-After": str(QUEUE_FULL_RETRY_AFTER_SECONDS)},
        )


@router.get(
    "/jobs/{job_id}",
    response_model=JobResponse,
    responses=error_responses(
        {
            404: [ErrorCode.JOB_NOT_FOUND],
            503: [ErrorCode.QUEUE_UNAVAILABLE, ErrorCode.DATABASE_UNAVAILABLE],
        }
    ),
)
def get_job(
    job_id: str,
    client: Authenticated,
) -> dict:
    """The job's status: queued, running, done (with `result`) or failed (with `error`)."""

    try:
        job = (
            dependencies.get_application().job_queue.get(job_id)
            if JOB_ID.fullmatch(job_id)
            else None
        )

    except RedisError as exc:
        raise queue_unavailable() from exc

    # Another client's job answers exactly like a missing one, so job IDs
    # can't be used to learn what other clients are doing.
    if job is None or job.client != client:
        raise ApiError(404, ErrorCode.JOB_NOT_FOUND, "Job not found")

    return job.public()
