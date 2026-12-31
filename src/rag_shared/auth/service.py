from __future__ import annotations

import logging
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import Engine, and_, delete, func, or_, select, update
from sqlalchemy.orm import Session

from ..db import AuthSession, PasswordResetToken, RefreshToken, User
from ..interfaces import Cache
from ..observability import log_fields, record_login_check
from . import lockout
from .passwords import verify_password
from .permissions import Principal, Role
from .sessions import UNKNOWN_CLIENT, ClientInfo, EndReason, end_sessions
from .tokens import AccessTokens, hash_refresh_token, new_refresh_token

logger = logging.getLogger(__name__)

# However often a login is refreshed, it ends after this long.
SESSION_LIFETIME = timedelta(days=30)
# And earlier when nobody uses it for this long.
REFRESH_LIFETIME = timedelta(days=7)
# Ended logins stay a little longer, for looking into a problem.
KEEP_ENDED_SESSIONS = timedelta(days=1)

# The portal is for admins only, also when an admin loses that role later.
_MAY_USE_APP = or_(AuthSession.app == "chat", User.role == Role.ADMIN.value)

_LOGIN_COUNTS = and_(
    AuthSession.revoked_at.is_(None),
    AuthSession.expires_at > func.now(),
    User.is_active,
    _MAY_USE_APP,
)


@dataclass(frozen=True, slots=True)
class TokenPair:
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    refresh_expires_in: int  # seconds


def normalize_email(email: str) -> str:
    return unicodedata.normalize("NFKC", email.strip()).casefold()


def log_in(
    engine: Engine,
    tokens: AccessTokens,
    email: str,
    password: str,
    client: ClientInfo = UNKNOWN_CLIENT,
) -> TokenPair | None:
    """None when the login is refused, whatever the reason."""

    app = tokens.audience

    with Session(engine) as db:
        user = db.scalar(select(User).where(User.email == normalize_email(email)))

    # Always, also for a locked account: the answer must not come back faster.
    password_ok = verify_password(password, user.password_hash if user else None)

    if user is None:
        logger.warning("Login refused", extra=log_fields(user_id=None, app=app))
        return None

    now = datetime.now(timezone.utc)

    with Session(engine) as db, db.begin():
        if password_ok and _let_in(db, app, user, now):
            login = AuthSession(
                id=uuid.uuid4(),
                user_id=user.id,
                app=app,
                expires_at=now + SESSION_LIFETIME,
                ip=client.ip,
                user_agent=client.user_agent,
            )
            db.add(login)
            db.flush()  # before the refresh token that points to it
            pair = _new_pair(db, tokens, user.id, login.id, login.expires_at, now)
            locked = False
        else:
            pair = None
            locked = lockout.count_failure(db, app, user.id)

    if pair is None:
        logger.warning(
            "Login refused", extra=log_fields(user_id=user.id, app=app, locked=locked)
        )
    else:
        logger.info("Logged in", extra=log_fields(user_id=user.id, app=app))

    return pair


def _let_in(db: Session, app: str, user: User, now: datetime) -> bool:
    """
    The rest of the login check, on the row as it is now.

    Checking a password takes a while, and an admin may have disabled the user
    or replaced the password meanwhile.
    """

    may_use_app = [] if app == "chat" else [User.role == Role.ADMIN.value]

    entered = db.scalar(
        update(User)
        .where(
            User.id == user.id,
            User.password_hash == user.password_hash,
            User.is_active,
            lockout.is_open(app),
            *may_use_app,
        )
        .values({User.last_login_at: now, **lockout.cleared(app)})
        .returning(User.id)
        .execution_options(synchronize_session=False)
    )

    return entered is not None


def _new_pair(
    db: Session,
    tokens: AccessTokens,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    session_expires_at: datetime,
    now: datetime,
) -> TokenPair:
    refresh_token = new_refresh_token()
    expires_at = min(now + REFRESH_LIFETIME, session_expires_at)

    db.add(
        RefreshToken(
            session_id=session_id,
            token_hash=hash_refresh_token(refresh_token),
            expires_at=expires_at,
        )
    )

    return TokenPair(
        access_token=tokens.create(user_id, session_id),
        refresh_token=refresh_token,
        refresh_expires_in=int((expires_at - now).total_seconds()),
    )


def refresh_login(
    engine: Engine, tokens: AccessTokens, refresh_token: str, cache: Cache | None = None
) -> TokenPair | None:
    """
    Trade a refresh token for a new pair. Each one works once.

    A second use means that two people have it, and nobody can tell which one
    is the thief: the whole login ends, for both.
    """

    now = datetime.now(timezone.utc)
    query = (
        select(
            RefreshToken,
            AuthSession.user_id,
            AuthSession.expires_at,
            _LOGIN_COUNTS.label("login_counts"),
        )
        .join(AuthSession, AuthSession.id == RefreshToken.session_id)
        .join(User, User.id == AuthSession.user_id)
        .where(
            RefreshToken.token_hash == hash_refresh_token(refresh_token),
            AuthSession.app == tokens.audience,
        )
        # Of two requests at once, the second waits here and then sees used_at.
        .with_for_update(of=RefreshToken)
    )

    with Session(engine) as db, db.begin():
        found = db.execute(query).one_or_none()

        if found is None:
            return None

        token, user_id, session_expires_at, login_counts = found
        session_id = token.session_id

        if token.used_at is None:
            if not login_counts or token.expires_at <= now:
                return None

            token.used_at = now
            db.execute(
                update(AuthSession)
                .where(AuthSession.id == session_id)
                .values(last_used_at=now)
                .execution_options(synchronize_session=False)
            )
            return _new_pair(db, tokens, user_id, session_id, session_expires_at, now)

        ended = end_sessions(db, AuthSession.id == session_id, EndReason.REFRESH_REUSE)

    forget_login(cache, tokens.audience, session_id)

    if ended:
        logger.warning(
            "Refresh token used twice: login ended",
            extra=log_fields(user_id=user_id, auth_session_id=session_id, app=tokens.audience),
        )

    return None


def get_user(engine: Engine, user_id: uuid.UUID) -> User:
    """The user of a request that is logged in, so it exists."""

    with Session(engine) as db:
        return db.get_one(User, user_id)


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
            _LOGIN_COUNTS,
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


def forget_logins(cache: Cache | None, app: str, session_ids: list[uuid.UUID]) -> None:
    for session_id in session_ids:
        forget_login(cache, app, session_id)


def forget_login(cache: Cache | None, app: str, session_id: uuid.UUID) -> None:
    """Call after the database commit, never before."""

    if cache is not None:
        cache.delete(_cache_key(app, session_id))


def log_out(engine: Engine, session_id: uuid.UUID) -> None:
    with Session(engine) as db, db.begin():
        end_sessions(db, AuthSession.id == session_id, EndReason.LOGOUT)


def log_out_everywhere(engine: Engine, user_id: uuid.UUID) -> list[uuid.UUID]:
    """End all of the user's logins, in chat and in the portal."""

    with Session(engine) as db, db.begin():
        return end_sessions(db, AuthSession.user_id == user_id, EndReason.LOGOUT_ALL)


def log_out_with_refresh_token(engine: Engine, tokens: AccessTokens, refresh_token: str) -> None:
    """For the portal, whose access token may be long expired at logout."""

    login = select(RefreshToken.session_id).where(
        RefreshToken.token_hash == hash_refresh_token(refresh_token)
    )

    with Session(engine) as db, db.begin():
        end_sessions(
            db,
            and_(AuthSession.id.in_(login), AuthSession.app == tokens.audience),
            EndReason.LOGOUT,
        )


def delete_ended_sessions(engine: Engine) -> int:
    """
    Delete logins past their last day, and password tokens nobody can use any more.

    PostgreSQL deletes the refresh tokens of a login with it.
    """

    last_day = datetime.now(timezone.utc) - KEEP_ENDED_SESSIONS

    with engine.begin() as connection:
        connection.execute(
            delete(PasswordResetToken).where(PasswordResetToken.expires_at < last_day)
        )
        return connection.execute(
            delete(AuthSession).where(AuthSession.expires_at < last_day)
        ).rowcount
