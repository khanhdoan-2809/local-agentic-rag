"""Request and response bodies of docs/openapi-admin.json."""

from __future__ import annotations

import re
import unicodedata
import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from rag_shared.auth.service import normalize_email
from rag_shared.db.audit import AuditAction

Role = Literal["user", "admin"]

_EMAIL = re.compile(r"[^@\s\x00-\x1f\x7f]+@[^@\s\x00-\x1f\x7f]+\.[^@\s\x00-\x1f\x7f]+")


def _email(value: str) -> str:
    value = normalize_email(value)

    if not _EMAIL.fullmatch(value) or len(value) > 254:
        raise ValueError("This is not an email address")

    return value


def _name(value: str) -> str | None:
    """Nothing but spaces is no name."""

    value = " ".join(unicodedata.normalize("NFC", value).split())

    if not value.isprintable():
        raise ValueError("The name has characters that can't be shown")

    return value or None


Email = Annotated[str, Field(max_length=254), AfterValidator(_email)]
FullName = Annotated[str, Field(max_length=200), AfterValidator(_name)] | None


class CreateUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Email
    full_name: FullName = None
    role: Role = "user"


def _hide_defaults(schema: dict[str, Any]) -> None:
    for field in schema["properties"].values():
        field.pop("default", None)


class UpdateUserRequest(BaseModel):
    """Send only what changes."""

    model_config = ConfigDict(extra="forbid", json_schema_extra=_hide_defaults)

    # The defaults only mean "not sent": the route reads model_fields_set.
    email: Email = ""
    full_name: FullName = None
    role: Role = "user"
    is_active: bool = True


class PageResponse(BaseModel):
    total: int = Field(description="How many there are on all pages")
    limit: int
    offset: int


class UserSummary(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str | None
    role: Role
    is_active: bool
    has_password: bool = Field(
        description="False until the user has chosen a password with a token"
    )
    locked_until: datetime | None = Field(
        description="Too many failed logins in chat. Null when not locked"
    )
    admin_locked_until: datetime | None = Field(description="The same, for the portal")
    last_login_at: datetime | None
    created_at: datetime


class UserListResponse(PageResponse):
    items: list[UserSummary]


class UserResponse(UserSummary):
    active_sessions: int


class PasswordTokenResponse(BaseModel):
    token: str = Field(description="Shown only now. Give it to the user yourself")
    purpose: Literal["setup", "reset"]
    expires_at: datetime


class CreateUserResponse(BaseModel):
    user: UserResponse
    password_token: PasswordTokenResponse


class SessionResponse(BaseModel):
    id: uuid.UUID
    app: Literal["chat", "admin"]
    active: bool
    created_at: datetime
    last_used_at: datetime = Field(description="The last refresh, so up to 15 minutes old")
    expires_at: datetime
    revoked_at: datetime | None
    revoke_reason: str | None
    ip: str | None
    user_agent: str | None


class SessionListResponse(PageResponse):
    items: list[SessionResponse]


class AuditLogResponse(BaseModel):
    id: uuid.UUID
    created_at: datetime
    actor_id: uuid.UUID | None
    actor_email: str | None = Field(description="The email of today")
    action: AuditAction
    target_type: str
    target_id: str | None
    target_email: str | None = Field(description="The email of today, when it is a user")
    changes: dict[str, Any] = Field(description='{"role": ["user", "admin"]}: before and after')
    ip: str | None
    request_id: str | None = Field(
        description="To find the logs. The client may have chosen it: no proof of anything"
    )


class AuditLogListResponse(PageResponse):
    items: list[AuditLogResponse]


class UsageNumbers(BaseModel):
    chats: int
    failed_chats: int
    cache_hits: int
    llm_calls: int
    input_tokens: int
    output_tokens: int
    chats_without_token_count: int = Field(
        description="The model didn't report their tokens: the two sums miss them"
    )


class UsageDay(UsageNumbers):
    day: date = Field(description="In UTC")


class UsageResponse(BaseModel):
    days: list[UsageDay] = Field(description="Every day of the range, also quiet ones")
    total: UsageNumbers
