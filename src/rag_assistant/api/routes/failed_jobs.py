"""Failed ingest jobs that need a look (the dead-letter list), for admins only.

GET /failed-jobs lists them, POST /failed-jobs/{job_id}/retry tries one again.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request, Response
from redis.exceptions import RedisError

from rag_shared.api.errors import ApiError, ErrorCode, error_responses
from rag_shared.api.versioning import version_prefix
from rag_shared.auth.permissions import Permission
from rag_shared.db.audit import Actor
from rag_shared.observability import log_fields

from ...application import Application
from ...jobs import Job
from .. import dependencies
from ..dependencies import Client, CurrentActor
from ..schemas import FailedJobListResponse, JobResponse
from .jobs import JOB_ID, queue_unavailable, refuse_if_queue_full

logger = logging.getLogger("rag_assistant.api")

# On the router, so a route added here later is for admins too.
router = APIRouter(
    dependencies=[Depends(dependencies.require_permission(Permission.CORPUS_MANAGE))]
)


@router.get(
    "/failed-jobs",
    response_model=FailedJobListResponse,
    responses=error_responses(
        {
            403: [ErrorCode.PERMISSION_DENIED],
            503: [ErrorCode.QUEUE_UNAVAILABLE, ErrorCode.DATABASE_UNAVAILABLE],
        }
    ),
)
def list_failed_jobs() -> dict:
    """
    Every admin's failed jobs, newest first (at most 50). Kept for 7 days.

    A job whose file was deleted before it ran is not listed: trying again
    can't help.
    """

    try:
        failed = dependencies.get_application().job_queue.dead_letters()

    except RedisError as exc:
        raise queue_unavailable() from exc

    return {"jobs": [job.public() for job in failed]}


@router.post(
    "/failed-jobs/{job_id}/retry",
    status_code=202,
    response_model=JobResponse,
    responses=error_responses(
        {
            403: [ErrorCode.PERMISSION_DENIED],
            404: [ErrorCode.JOB_NOT_FOUND],
            429: [ErrorCode.RATE_LIMITED],
            503: [
                ErrorCode.QUEUE_FULL,
                ErrorCode.QUEUE_UNAVAILABLE,
                ErrorCode.DATABASE_UNAVAILABLE,
            ],
        }
    ),
)
def retry_failed_job(
    job_id: str,
    http_request: Request,
    client: Client,
    actor: CurrentActor,
    response: Response,
) -> dict:
    """
    Queue a new job for the same path and answer at once (202 Accepted).

    The new job is yours, whoever started the old one: poll the Location
    header (GET .../jobs/<id>). The old job leaves the list. 404 when it is
    not on the list, for example because somebody already retried it.
    """

    application = dependencies.get_application()

    try:
        refuse_if_queue_full(application, client)
        job = _retry(application, actor, job_id) if JOB_ID.fullmatch(job_id) else None

    except RedisError as exc:
        raise queue_unavailable() from exc

    if job is None:
        raise ApiError(404, ErrorCode.JOB_NOT_FOUND, "Not on the list of failed jobs")

    logger.info(
        "Failed ingest job retried",
        extra=log_fields(
            client=client, job_id=job.id, failed_job_id=job_id, path=job.relative_path
        ),
    )

    response.headers["Location"] = f"{version_prefix(http_request.url.path)}/jobs/{job.id}"

    return job.public()


def _retry(application: Application, actor: Actor, job_id: str) -> Job | None:
    queue = application.job_queue
    failed = queue.find_dead_letter(job_id)

    if failed is None:
        return None

    application.ingest_audit.record(actor, failed.relative_path)
    return queue.retry_dead_letter(job_id, str(actor.user_id))
