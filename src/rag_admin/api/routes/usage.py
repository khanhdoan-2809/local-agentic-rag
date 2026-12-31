"""GET /admin/usage: how much chat is used, per day."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from rag_shared.api.errors import ApiError, ErrorCode, error_responses
from rag_shared.auth.permissions import Permission

from ...usage import daily_usage
from ..dependencies import Tools, require_permission
from ..schemas import UsageResponse

DEFAULT_DAYS = 30
MAX_DAYS = 366

router = APIRouter(
    prefix="/admin/usage",
    dependencies=[Depends(require_permission(Permission.USAGE_READ))],
)


@router.get(
    "",
    response_model=UsageResponse,
    responses=error_responses(
        {403: [ErrorCode.PERMISSION_DENIED], 503: [ErrorCode.DATABASE_UNAVAILABLE]}
    ),
)
def usage(
    tools: Tools,
    first: Annotated[
        date | None, Query(alias="from", description="Default: 30 days with `to`")
    ] = None,
    last: Annotated[
        date | None, Query(alias="to", description="Included. Default: today, in UTC")
    ] = None,
    user_id: uuid.UUID | None = None,
) -> dict:
    """Days are in UTC. At most 366 of them."""

    last = last or datetime.now(timezone.utc).date()

    if not 1900 < last.year < 9999:
        raise _bad_range("This date is out of range")

    first = first or last - timedelta(days=DEFAULT_DAYS - 1)

    if not 0 <= (last - first).days < MAX_DAYS:
        raise _bad_range(f"`from` must be before `to`, and at most {MAX_DAYS} days")

    return daily_usage(tools.db_engine, first, last, user_id)


def _bad_range(detail: str) -> ApiError:
    return ApiError(422, ErrorCode.VALIDATION_FAILED, detail)
