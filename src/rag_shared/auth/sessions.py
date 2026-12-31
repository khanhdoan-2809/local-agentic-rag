"""What ends a login, and who started it. service.py starts them."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import ColumnElement, func, update
from sqlalchemy.orm import Session

from ..db import AuthSession


class EndReason(StrEnum):
    LOGOUT = "logout"
    LOGOUT_ALL = "logout_all"
    PASSWORD_CHANGE = "password_change"
    PASSWORD_RESET = "password_reset"
    DISABLED = "disabled"
    ROLE_CHANGE = "role_change"
    EMAIL_CHANGE = "email_change"
    REFRESH_REUSE = "refresh_reuse"
    ENDED_BY_ADMIN = "ended_by_admin"


@dataclass(frozen=True, slots=True)
class ClientInfo:
    """Where a request comes from, as far as the API can tell."""

    ip: str | None = None
    user_agent: str | None = None


UNKNOWN_CLIENT = ClientInfo()


def end_sessions(db: Session, which: ColumnElement[bool], reason: EndReason) -> list[uuid.UUID]:
    """The logins this ended. One that had ended before is not among them."""

    return list(
        db.scalars(
            update(AuthSession)
            .where(which, AuthSession.revoked_at.is_(None))
            .values(revoked_at=func.now(), revoke_reason=reason.value)
            .returning(AuthSession.id)
            .execution_options(synchronize_session=False)
        )
    )
