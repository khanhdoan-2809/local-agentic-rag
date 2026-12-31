"""The audit log: who changed what. See AuditLog in models.py."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from sqlalchemy import Connection, insert
from sqlalchemy.orm import Session

from ..observability import get_request_id
from .models import AuditLog


class AuditAction(StrEnum):
    USER_CREATED = "USER_CREATED"
    USER_UPDATED = "USER_UPDATED"
    USER_DISABLED = "USER_DISABLED"
    USER_ENABLED = "USER_ENABLED"
    USER_ROLE_CHANGED = "USER_ROLE_CHANGED"
    SESSION_REVOKED = "SESSION_REVOKED"
    PASSWORD_RESET_ISSUED = "PASSWORD_RESET_ISSUED"
    CORPUS_INGEST_REQUESTED = "CORPUS_INGEST_REQUESTED"


@dataclass(frozen=True, slots=True)
class Actor:
    """The admin who does it."""

    user_id: uuid.UUID
    ip: str | None = None


def record(
    db: Session | Connection,
    actor: Actor,
    action: AuditAction,
    target_type: str,
    target_id: str | None,
    changes: dict[str, Any],
) -> None:
    """
    Add a row in the caller's transaction, so both commit or neither does.

    Never put a password, a hash or a token in `changes`.
    """

    # Core, not db.add(): that would read the row back, which rag_chat may not.
    db.execute(
        insert(AuditLog).values(
            actor_id=actor.user_id,
            action=action.value,
            target_type=target_type,
            target_id=target_id,
            changes=changes,
            ip=actor.ip,
            request_id=get_request_id(),
        )
    )
