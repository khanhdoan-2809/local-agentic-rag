"""GET /admin/audit-logs: who changed what. Nothing edits or deletes these rows."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import AwareDatetime

from rag_shared.api.errors import ErrorCode, error_responses
from rag_shared.auth.permissions import Permission
from rag_shared.db.audit import AuditAction

from ...audit_logs import AuditFilter
from ...audit_logs import list_audit_logs as find_audit_logs
from ...paging import Page
from ..dependencies import Tools, require_permission
from ..parameters import Limit, Offset
from ..schemas import AuditLogListResponse

router = APIRouter(
    prefix="/admin/audit-logs",
    dependencies=[Depends(require_permission(Permission.AUDIT_READ))],
)


@router.get(
    "",
    response_model=AuditLogListResponse,
    responses=error_responses(
        {403: [ErrorCode.PERMISSION_DENIED], 503: [ErrorCode.DATABASE_UNAVAILABLE]}
    ),
)
def list_audit_logs(
    tools: Tools,
    actor_id: uuid.UUID | None = None,
    action: AuditAction | None = None,
    target_id: Annotated[str | None, Query(max_length=500, pattern=r"^[^\x00]*$")] = None,
    since: Annotated[
        AwareDatetime | None, Query(alias="from", description="With a time zone")
    ] = None,
    until: Annotated[
        AwareDatetime | None, Query(alias="to", description="Not included")
    ] = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> Page:
    """Newest first."""

    return find_audit_logs(
        tools.db_engine, AuditFilter(actor_id, action, target_id, since, until), limit, offset
    )
