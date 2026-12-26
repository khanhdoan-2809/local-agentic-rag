from __future__ import annotations

import unicodedata
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import Engine, func, select, update
from sqlalchemy.orm import Session

from ..db import AuthSession, User
from .passwords import verify_password
from .permissions import Principal, Role
from .tokens import AccessTokens

SESSION_LIFETIME = timedelta(days=30)


def normalize_email(email: str) -> str:
    return unicodedata.normalize("NFKC", email.strip()).casefold()


def log_in(engine: Engine, tokens: AccessTokens, email: str, password: str) -> str | None:
    """An access token, or None when the login is refused, whatever the reason."""

    with Session(engine) as db:
        user = db.scalar(select(User).where(User.email == normalize_email(email)))

    password_ok = verify_password(password, user.password_hash if user else None)

    if user is None or not password_ok or not user.is_active:
        return None

    now = datetime.now(timezone.utc)
    session_id = uuid.uuid4()

    with Session(engine) as db, db.begin():
        db.add(
            AuthSession(
                id=session_id,
                user_id=user.id,
                app=tokens.audience,
                expires_at=now + SESSION_LIFETIME,
            )
        )
        db.execute(update(User).where(User.id == user.id).values(last_login_at=now))

    return tokens.create(user.id, session_id)


def find_principal(engine: Engine, tokens: AccessTokens, token: str) -> Principal | None:
    """Who sent this token, or None when it is not valid any more."""

    claims = tokens.read(token)

    if claims is None:
        return None

    query = (
        select(User.role)
        .join(AuthSession, AuthSession.user_id == User.id)
        .where(
            AuthSession.id == claims.session_id,
            AuthSession.user_id == claims.user_id,
            AuthSession.app == tokens.audience,
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > func.now(),
            User.is_active,
        )
    )

    with Session(engine) as db:
        role = db.scalar(query)

    if role is None:
        return None

    return Principal(claims.user_id, claims.session_id, Role(role))


def log_out(engine: Engine, session_id: uuid.UUID) -> None:
    with Session(engine) as db, db.begin():
        db.execute(
            update(AuthSession)
            .where(AuthSession.id == session_id, AuthSession.revoked_at.is_(None))
            .values(revoked_at=func.now())
        )
