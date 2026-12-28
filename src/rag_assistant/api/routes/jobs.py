"""GET /jobs/{job_id}: the status of an ingest job."""

from __future__ import annotations

import re

from fastapi import APIRouter
from redis.exceptions import RedisError

from rag_shared.api.errors import ApiError, ErrorCode, error_responses

from .. import dependencies
from ..dependencies import Authenticated
from ..schemas import JobResponse

# Sent with a 503 when the job queue (Redis) is unreachable.
QUEUE_RETRY_AFTER_SECONDS = 10

# Job IDs are uuid4().hex. Anything else cannot be a job: 404 without a lookup.
JOB_ID = re.compile(r"[0-9a-f]{32}")

router = APIRouter()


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
        raise ApiError(
            status_code=503,
            code=ErrorCode.QUEUE_UNAVAILABLE,
            detail="Job queue unavailable. Retry shortly.",
            headers={"Retry-After": str(QUEUE_RETRY_AFTER_SECONDS)},
        ) from exc

    # Another client's job answers exactly like a missing one, so job IDs
    # can't be used to learn what other clients are doing.
    if job is None or job.client != client:
        raise ApiError(404, ErrorCode.JOB_NOT_FOUND, "Job not found")

    return job.public()
