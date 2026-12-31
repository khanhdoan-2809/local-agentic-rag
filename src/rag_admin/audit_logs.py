"""Read the audit log. rag_shared/db/audit.py writes it."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Engine, Select, func, select
from sqlalchemy.orm import Session

from rag_shared.db import AuditLog, User

from .paging import Page


@dataclass(frozen=True, slots=True)
class AuditFilter:
    actor_id: uuid.UUID | None = None
    action: str | None = None
    target_id: str | None = None
    since: datetime | None = None
    until: datetime | None = None

    def apply(self, query: Select) -> Select:
        equal = {
            AuditLog.actor_id: self.actor_id,
            AuditLog.action: self.action,
            AuditLog.target_id: self.target_id,
        }
        query = query.where(*(column == value for column, value in equal.items() if value))

        if self.since is not None:
            query = query.where(AuditLog.created_at >= self.since)

        if self.until is not None:
            query = query.where(AuditLog.created_at < self.until)

        return query


def list_audit_logs(engine: Engine, wanted: AuditFilter, limit: int, offset: int) -> Page:
    """Newest first."""

    with Session(engine) as db:
        total = db.scalar(wanted.apply(select(func.count()).select_from(AuditLog))) or 0
        rows = db.scalars(
            wanted.apply(select(AuditLog))
            .order_by(AuditLog.created_at.desc(), AuditLog.id)
            .limit(limit)
            .offset(offset)
        ).all()
        emails = _emails(db, rows)

        return Page([_view(row, emails) for row in rows], total, limit, offset)


def _emails(db: Session, rows: Any) -> dict[str, str]:
    """Today's email of every user on the page. IDs alone tell a reader nothing."""

    ids = {row.actor_id for row in rows if row.actor_id}
    ids |= {uuid.UUID(row.target_id) for row in rows if row.target_type == "user"}

    found = db.execute(select(User.id, User.email).where(User.id.in_(ids)))
    return {str(user_id): email for user_id, email in found}


def _view(row: AuditLog, emails: dict[str, str]) -> dict[str, Any]:
    return {
        "id": row.id,
        "created_at": row.created_at,
        "actor_id": row.actor_id,
        "actor_email": emails.get(str(row.actor_id)),
        "action": row.action,
        "target_type": row.target_type,
        "target_id": row.target_id,
        "target_email": emails.get(row.target_id or ""),
        "changes": row.changes,
        "ip": row.ip,
        "request_id": row.request_id,
    }
