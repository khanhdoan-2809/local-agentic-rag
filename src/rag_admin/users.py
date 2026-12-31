"""User accounts: list, create, change, and the tokens to set a password with."""

from __future__ import annotations

import secrets
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from sqlalchemy import Engine, Select, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from rag_shared.auth import lockout
from rag_shared.auth.passwords import has_password, unusable_password
from rag_shared.auth.permissions import Role
from rag_shared.auth.sessions import EndReason, end_sessions
from rag_shared.auth.tokens import hash_refresh_token
from rag_shared.db import AuthSession, PasswordResetToken, User
from rag_shared.db.audit import Actor, AuditAction, record

from .paging import Page
from .sessions import count_active_sessions

RESET_LIFETIME = timedelta(minutes=30)

SORTS = {
    "created_at": User.created_at.asc(),
    "-created_at": User.created_at.desc(),
    "last_login_at": User.last_login_at.asc().nulls_last(),
    "-last_login_at": User.last_login_at.desc().nulls_last(),
}


class UserNotFound(Exception):
    pass


class EmailTaken(Exception):
    pass


class LastAdmin(Exception):
    """Nobody could manage the accounts after this change."""


@dataclass(frozen=True, slots=True)
class PasswordToken:
    """Shown once. The database keeps only its hash."""

    token: str = field(repr=False)
    purpose: Literal["setup", "reset"]
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class UserFilter:
    text: str | None = None  # in the email or the name
    role: str | None = None
    is_active: bool | None = None

    def apply(self, query: Select) -> Select:
        if self.text:
            text = unicodedata.normalize("NFC", self.text)
            query = query.where(
                or_(
                    User.email.icontains(text, autoescape=True),
                    User.full_name.icontains(text, autoescape=True),
                )
            )

        if self.role is not None:
            query = query.where(User.role == self.role)

        if self.is_active is not None:
            query = query.where(User.is_active == self.is_active)

        return query


def list_users(engine: Engine, wanted: UserFilter, sort: str, limit: int, offset: int) -> Page:
    with Session(engine) as db:
        total = db.scalar(wanted.apply(select(func.count()).select_from(User))) or 0
        users = db.scalars(
            wanted.apply(select(User)).order_by(SORTS[sort], User.id).limit(limit).offset(offset)
        ).all()

        return Page([_summary(user) for user in users], total, limit, offset)


def get_user(engine: Engine, user_id: uuid.UUID) -> dict[str, Any]:
    with Session(engine) as db:
        user = db.get(User, user_id)

        if user is None:
            raise UserNotFound

        return _detail(db, user)


def create_user(
    engine: Engine,
    actor: Actor,
    *,
    email: str,
    full_name: str | None,
    role: str,
    setup_lifetime: timedelta,
) -> tuple[dict[str, Any], PasswordToken]:
    """The user can't log in before choosing a password with the token."""

    user = User(
        id=uuid.uuid4(),
        email=email,
        full_name=full_name,
        role=role,
        password_hash=unusable_password(),
    )
    created = {"email": email, "full_name": full_name, "role": role}

    try:
        with Session(engine) as db, db.begin():
            db.add(user)
            db.flush()
            token = _issue_token(db, actor, user.id, "setup", setup_lifetime)
            _record(
                db,
                actor,
                AuditAction.USER_CREATED,
                user,
                {name: [None, value] for name, value in created.items() if value is not None},
            )
            return _detail(db, user), token
    except IntegrityError as exc:
        raise _email_taken(exc) from exc


def update_user(
    engine: Engine, actor: Actor, user_id: uuid.UUID, values: dict[str, Any]
) -> dict[str, Any]:
    """
    Change full_name, email, role or is_active. What stays the same is not logged.

    A new role or email, and disabling, end all the user's logins.
    """

    try:
        with Session(engine) as db, db.begin():
            # Before the user's own row, and always in the same order, or two admins
            # demoting each other could wait for each other forever.
            active_admins = _lock_active_admins(db) if _may_remove_admin(values) else []
            user = _lock_user(db, user_id)

            changes = {
                name: [getattr(user, name), value]
                for name, value in values.items()
                if getattr(user, name) != value
            }

            if _may_remove_admin(_new_values(changes)) and active_admins == [user.id]:
                raise LastAdmin

            for name, value in _new_values(changes).items():
                setattr(user, name, value)

            db.flush()
            _record_changes(db, actor, user, changes)
            _end_logins(db, user, changes)

            return _detail(db, user)
    except IntegrityError as exc:
        raise _email_taken(exc) from exc


def issue_password_reset(engine: Engine, actor: Actor, user_id: uuid.UUID) -> PasswordToken:
    """The old password stops working now, not when the token is used."""

    password_hash = unusable_password()

    with Session(engine) as db, db.begin():
        user = _lock_user(db, user_id)
        db.execute(
            update(User)
            .where(User.id == user.id)
            .values(
                {
                    User.password_hash: password_hash,
                    User.password_changed_at: None,
                    **lockout.cleared("chat"),
                    **lockout.cleared("admin"),
                }
            )
            .execution_options(synchronize_session=False)
        )
        end_sessions(db, AuthSession.user_id == user.id, EndReason.PASSWORD_RESET)
        token = _issue_token(db, actor, user.id, "reset", RESET_LIFETIME)
        _record(db, actor, AuditAction.PASSWORD_RESET_ISSUED, user, {})

        return token


def _new_values(changes: dict[str, list[Any]]) -> dict[str, Any]:
    return {name: after for name, (_, after) in changes.items()}


def _may_remove_admin(values: dict[str, Any]) -> bool:
    return values.get("role") == Role.USER or values.get("is_active") is False


def _lock_active_admins(db: Session) -> list[uuid.UUID]:
    return list(
        db.scalars(
            select(User.id)
            .where(User.role == Role.ADMIN.value, User.is_active)
            .order_by(User.id)
            .with_for_update(key_share=True)
        )
    )


def _lock_user(db: Session, user_id: uuid.UUID) -> User:
    user = db.scalar(select(User).where(User.id == user_id).with_for_update(key_share=True))

    if user is None:
        raise UserNotFound

    return user


def _record(
    db: Session, actor: Actor, action: AuditAction, user: User, changes: dict[str, Any]
) -> None:
    record(db, actor, action, "user", str(user.id), changes)


def _record_changes(
    db: Session, actor: Actor, user: User, changes: dict[str, list[Any]]
) -> None:
    profile = {name: changes[name] for name in ("full_name", "email") if name in changes}

    if profile:
        _record(db, actor, AuditAction.USER_UPDATED, user, profile)

    if "role" in changes:
        _record(db, actor, AuditAction.USER_ROLE_CHANGED, user, {"role": changes["role"]})

    if "is_active" in changes:
        action = AuditAction.USER_ENABLED if user.is_active else AuditAction.USER_DISABLED
        _record(db, actor, action, user, {"is_active": changes["is_active"]})


def _end_logins(db: Session, user: User, changes: dict[str, list[Any]]) -> None:
    if "is_active" in changes and not user.is_active:
        _cancel_tokens(db, user.id)
        reason = EndReason.DISABLED
    elif "role" in changes:
        reason = EndReason.ROLE_CHANGE
    elif "email" in changes:
        reason = EndReason.EMAIL_CHANGE
    else:
        return

    end_sessions(db, AuthSession.user_id == user.id, reason)


def _issue_token(
    db: Session,
    actor: Actor,
    user_id: uuid.UUID,
    purpose: Literal["setup", "reset"],
    lifetime: timedelta,
) -> PasswordToken:
    _cancel_tokens(db, user_id)

    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(timezone.utc) + lifetime
    db.add(
        PasswordResetToken(
            user_id=user_id,
            created_by=actor.user_id,
            purpose=purpose,
            token_hash=hash_refresh_token(token),
            expires_at=expires_at,
        )
    )
    db.flush()

    return PasswordToken(token, purpose, expires_at)


def _cancel_tokens(db: Session, user_id: uuid.UUID) -> None:
    db.execute(
        update(PasswordResetToken)
        .where(PasswordResetToken.user_id == user_id, PasswordResetToken.used_at.is_(None))
        .values(used_at=func.now())
        .execution_options(synchronize_session=False)
    )


def _email_taken(exc: IntegrityError) -> Exception:
    constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)

    return EmailTaken() if constraint == "uq_users_email" else exc


def _summary(user: User) -> dict[str, Any]:
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role,
        "is_active": user.is_active,
        "has_password": has_password(user.password_hash),
        "locked_until": _if_ahead(user.locked_until),
        "admin_locked_until": _if_ahead(user.admin_locked_until),
        "last_login_at": user.last_login_at,
        "created_at": user.created_at,
    }


def _detail(db: Session, user: User) -> dict[str, Any]:
    return {**_summary(user), "active_sessions": count_active_sessions(db, user.id)}


def _if_ahead(until: datetime | None) -> datetime | None:
    """A lock that is over is no lock."""

    return until if until is not None and until > datetime.now(timezone.utc) else None
