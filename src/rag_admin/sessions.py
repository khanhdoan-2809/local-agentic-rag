"""A user's logins, in chat and in the portal."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import ColumnElement, Engine, and_, func, select
from sqlalchemy.orm import Session

from rag_shared.auth.service import REFRESH_LIFETIME
from rag_shared.auth.sessions import EndReason, end_sessions
from rag_shared.db import AuthSession, User
from rag_shared.db.audit import Actor, AuditAction, record

from .paging import Page


class SessionNotFound(Exception):
    pass


def _is_active() -> ColumnElement[bool]:
    """Not ended, and still able to refresh."""

    return and_(
        AuthSession.revoked_at.is_(None),
        AuthSession.expires_at > func.now(),
        AuthSession.last_used_at > func.now() - REFRESH_LIFETIME,
    )


def count_active_sessions(db: Session, user_id: uuid.UUID) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(AuthSession)
            .where(AuthSession.user_id == user_id, _is_active())
        )
        or 0
    )


def list_sessions(engine: Engine, user_id: uuid.UUID, limit: int, offset: int) -> Page | None:
    """Newest first, ended ones too. None when there is no such user."""

    mine = AuthSession.user_id == user_id

    with Session(engine) as db:
        if db.get(User, user_id) is None:
            return None

        total = db.scalar(select(func.count()).select_from(AuthSession).where(mine)) or 0
        rows = db.execute(
            select(AuthSession, _is_active())
            .where(mine)
            .order_by(AuthSession.created_at.desc(), AuthSession.id)
            .limit(limit)
            .offset(offset)
        ).all()

        return Page([_view(login, active) for login, active in rows], total, limit, offset)


def _view(login: AuthSession, active: bool) -> dict[str, Any]:
    return {
        "id": login.id,
        "app": login.app,
        "active": active,
        "created_at": login.created_at,
        "last_used_at": login.last_used_at,
        "expires_at": login.expires_at,
        "revoked_at": login.revoked_at,
        "revoke_reason": login.revoke_reason,
        "ip": login.ip,
        "user_agent": login.user_agent,
    }


def end_one_session(
    engine: Engine, actor: Actor, user_id: uuid.UUID, session_id: uuid.UUID
) -> None:
    this_one = and_(AuthSession.user_id == user_id, AuthSession.id == session_id)

    with Session(engine) as db, db.begin():
        if db.scalar(select(AuthSession.id).where(this_one)) is None:
            raise SessionNotFound

        _end(db, actor, user_id, this_one)


def end_all_sessions(engine: Engine, actor: Actor, user_id: uuid.UUID) -> bool:
    """False when there is no such user."""

    with Session(engine) as db, db.begin():
        if db.get(User, user_id) is None:
            return False

        _end(db, actor, user_id, AuthSession.user_id == user_id)
        return True


def _end(db: Session, actor: Actor, user_id: uuid.UUID, which: ColumnElement[bool]) -> None:
    ended = end_sessions(db, which, EndReason.ENDED_BY_ADMIN)

    if ended:
        record(
            db,
            actor,
            AuditAction.SESSION_REVOKED,
            "user",
            str(user_id),
            {"sessions": [str(session_id) for session_id in ended]},
        )
