from __future__ import annotations

import unicodedata
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import Engine, func, select, update
from sqlalchemy.orm import Session

from ..db import AuthSession, User
from ..interfaces import Cache
from ..observability import record_login_check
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


def _cache_key(app: str, session_id: uuid.UUID) -> str:
    return f"{app}:{session_id}"


def find_principal_cached(
    cache: Cache | None, engine: Engine, tokens: AccessTokens, token: str
) -> Principal | None:
    """find_principal with a short-lived copy in front. PostgreSQL holds the truth."""

    claims = tokens.read(token)

    if claims is None:
        return None

    if cache is None:
        return find_principal(engine, tokens, token)

    key = _cache_key(tokens.audience, claims.session_id)
    saved = cache.get(key)

    if saved is not None and saved.user_id == claims.user_id:
        record_login_check(cache_hit=True)
        return saved

    record_login_check(cache_hit=False)
    principal = find_principal(engine, tokens, token)

    if principal is not None:
        cache.set(key, principal)

    return principal


def forget_login(cache: Cache | None, app: str, session_id: uuid.UUID) -> None:
    """Call after the database commit, never before."""

    if cache is not None:
        cache.delete(_cache_key(app, session_id))


def log_out(engine: Engine, session_id: uuid.UUID) -> None:
    with Session(engine) as db, db.begin():
        db.execute(
            update(AuthSession)
            .where(AuthSession.id == session_id, AuthSession.revoked_at.is_(None))
            .values(revoked_at=func.now())
        )
