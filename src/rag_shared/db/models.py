from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    MetaData,
    Text,
    func,
    true,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "pk": "pk_%(table_name)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s",
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
        }
    )
    type_annotation_map = {str: Text, datetime: DateTime(timezone=True)}


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("role IN ('user', 'admin')", name="role"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(unique=True)  # always lower case
    full_name: Mapped[str | None]
    password_hash: Mapped[str]
    role: Mapped[str] = mapped_column(server_default="user")
    is_active: Mapped[bool] = mapped_column(server_default=true())

    # Failed logins, counted separately for chat and for the admin portal.
    failed_login_count: Mapped[int] = mapped_column(server_default="0")
    locked_until: Mapped[datetime | None]
    admin_failed_login_count: Mapped[int] = mapped_column(server_default="0")
    admin_locked_until: Mapped[datetime | None]

    # NULL until the user has chosen a password.
    password_changed_at: Mapped[datetime | None]
    last_login_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class AuthSession(Base):
    """One login, with all the refresh tokens it has had. Logging out ends it."""

    __tablename__ = "auth_sessions"
    __table_args__ = (CheckConstraint("app IN ('chat', 'admin')", name="app"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    app: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    # The login itself or its last refresh, so up to 15 minutes old.
    last_used_at: Mapped[datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None]
    revoke_reason: Mapped[str | None]  # an EndReason
    ip: Mapped[str | None]
    user_agent: Mapped[str | None]


class RefreshToken(Base):
    """Works once. Used ones are kept: seeing one again means that somebody copied it."""

    __tablename__ = "refresh_tokens"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("auth_sessions.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(unique=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]


class PasswordResetToken(Base):
    """Lets a user choose a password. An admin issues it, for a new account or a reset."""

    __tablename__ = "password_reset_tokens"
    __table_args__ = (CheckConstraint("purpose IN ('setup', 'reset')", name="purpose"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    purpose: Mapped[str]
    token_hash: Mapped[str] = mapped_column(unique=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]  # also set when a newer token replaces it


class AuditLog(Base):
    """What admins did. The APIs may add rows, never change or delete them."""

    __tablename__ = "audit_logs"
    __table_args__ = (Index(None, "target_type", "target_id"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    action: Mapped[str]
    target_type: Mapped[str]
    target_id: Mapped[str | None]
    changes: Mapped[dict[str, Any]] = mapped_column(JSON)  # {"role": ["user", "admin"]}
    ip: Mapped[str | None]
    request_id: Mapped[str | None]


class UsageEvent(Base):
    """One chat request. Never its text."""

    __tablename__ = "usage_events"
    __table_args__ = (Index(None, "user_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    model: Mapped[str]
    outcome: Mapped[str]  # ok | timeout | rejected | error
    cache_hit: Mapped[bool]
    llm_calls: Mapped[int]
    # NULL: the model didn't report them.
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]


class PausedQuestion(Base):
    """A chat question that waits for the user's reply. Its state holds the text of the chat."""

    __tablename__ = "paused_questions"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    chat_id: Mapped[str] = mapped_column(primary_key=True)
    version: Mapped[str]  # of the code that can read the state
    state: Mapped[bytes]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(index=True)
