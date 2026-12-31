"""/admin/users: the accounts, their logins and their password tokens."""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response

from rag_shared.api.errors import ApiError, ErrorCode, error_responses
from rag_shared.api.versioning import V1_PREFIX
from rag_shared.auth.permissions import Permission

from ... import sessions, users
from ...paging import Page
from ...users import PasswordToken, UserFilter
from ..dependencies import CurrentActor, Tools, require_permission
from ..parameters import Limit, Offset
from ..schemas import (
    CreateUserRequest,
    CreateUserResponse,
    PasswordTokenResponse,
    Role,
    SessionListResponse,
    UpdateUserRequest,
    UserListResponse,
    UserResponse,
)

router = APIRouter(
    prefix="/admin/users",
    dependencies=[Depends(require_permission(Permission.USERS_MANAGE))],
)

Sort = Literal["created_at", "-created_at", "last_login_at", "-last_login_at"]


def _errors(codes: dict[int, list[ErrorCode]] | None = None) -> dict:
    return error_responses(
        {
            403: [ErrorCode.PERMISSION_DENIED],
            503: [ErrorCode.DATABASE_UNAVAILABLE],
            **(codes or {}),
        }
    )


NOT_FOUND = {404: [ErrorCode.USER_NOT_FOUND]}


def _user_not_found() -> ApiError:
    return ApiError(404, ErrorCode.USER_NOT_FOUND, "There is no user with this ID")


def _email_taken() -> ApiError:
    return ApiError(409, ErrorCode.EMAIL_TAKEN, "Another user has this email address")


@router.get("", response_model=UserListResponse, responses=_errors())
def list_users(
    tools: Tools,
    q: Annotated[
        str | None,
        Query(max_length=200, pattern=r"^[^\x00]*$", description="Part of the email or name"),
    ] = None,
    role: Role | None = None,
    is_active: bool | None = None,
    sort: Annotated[Sort, Query(description="- for newest first")] = "-created_at",
    limit: Limit = 50,
    offset: Offset = 0,
) -> Page:
    return users.list_users(
        tools.db_engine, UserFilter(q, role, is_active), sort, limit, offset
    )


@router.post(
    "",
    status_code=201,
    response_model=CreateUserResponse,
    responses=_errors(
        {409: [ErrorCode.EMAIL_TAKEN], 503: [ErrorCode.SERVER_BUSY, ErrorCode.DATABASE_UNAVAILABLE]}
    ),
)
def create_user(
    body: CreateUserRequest, actor: CurrentActor, tools: Tools, response: Response
) -> dict:
    """
    The user gets no password: give them the token, to choose one themselves.

    It works once, within SETUP_TOKEN_HOURS (24).
    """

    try:
        user, token = users.create_user(
            tools.db_engine,
            actor,
            email=body.email,
            full_name=body.full_name,
            role=body.role,
            setup_lifetime=tools.setup_lifetime,
        )
    except users.EmailTaken as exc:
        raise _email_taken() from exc

    response.headers["Cache-Control"] = "no-store"
    response.headers["Location"] = f"{V1_PREFIX}/admin/users/{user['id']}"

    return {"user": user, "password_token": token}


@router.get("/{user_id}", response_model=UserResponse, responses=_errors(NOT_FOUND))
def get_user(user_id: uuid.UUID, tools: Tools) -> dict:
    try:
        return users.get_user(tools.db_engine, user_id)
    except users.UserNotFound as exc:
        raise _user_not_found() from exc


@router.patch(
    "/{user_id}",
    response_model=UserResponse,
    responses=_errors(NOT_FOUND | {409: [ErrorCode.EMAIL_TAKEN, ErrorCode.LAST_ADMIN]}),
)
def update_user(
    user_id: uuid.UUID, body: UpdateUserRequest, actor: CurrentActor, tools: Tools
) -> dict:
    """A new role or email, and disabling, end all the user's logins."""

    values = body.model_dump(include=body.model_fields_set)

    try:
        return users.update_user(tools.db_engine, actor, user_id, values)
    except users.UserNotFound as exc:
        raise _user_not_found() from exc
    except users.EmailTaken as exc:
        raise _email_taken() from exc
    except users.LastAdmin as exc:
        raise ApiError(
            409, ErrorCode.LAST_ADMIN, "This is the last active admin. Add another one first"
        ) from exc


@router.post(
    "/{user_id}/password-reset",
    status_code=201,
    response_model=PasswordTokenResponse,
    responses=_errors(
        NOT_FOUND | {503: [ErrorCode.SERVER_BUSY, ErrorCode.DATABASE_UNAVAILABLE]}
    ),
)
def reset_password(
    user_id: uuid.UUID, actor: CurrentActor, tools: Tools, response: Response
) -> PasswordToken:
    """
    A token to choose a new password with, valid for 30 minutes.

    The old password stops working now, all the user's logins end, and a login
    lock is cleared.
    """

    try:
        token = users.issue_password_reset(tools.db_engine, actor, user_id)
    except users.UserNotFound as exc:
        raise _user_not_found() from exc

    response.headers["Cache-Control"] = "no-store"
    return token


@router.get(
    "/{user_id}/sessions", response_model=SessionListResponse, responses=_errors(NOT_FOUND)
)
def list_sessions(
    user_id: uuid.UUID, tools: Tools, limit: Limit = 50, offset: Offset = 0
) -> Page:
    """Newest first, ended ones too."""

    page = sessions.list_sessions(tools.db_engine, user_id, limit, offset)

    if page is None:
        raise _user_not_found()

    return page


@router.delete("/{user_id}/sessions", status_code=204, responses=_errors(NOT_FOUND))
def end_all_sessions(user_id: uuid.UUID, actor: CurrentActor, tools: Tools) -> None:
    if not sessions.end_all_sessions(tools.db_engine, actor, user_id):
        raise _user_not_found()


@router.delete(
    "/{user_id}/sessions/{session_id}",
    status_code=204,
    responses=_errors({404: [ErrorCode.SESSION_NOT_FOUND]}),
)
def end_session(
    user_id: uuid.UUID, session_id: uuid.UUID, actor: CurrentActor, tools: Tools
) -> None:
    """Also 204 when it had ended before."""

    try:
        sessions.end_one_session(tools.db_engine, actor, user_id, session_id)
    except sessions.SessionNotFound as exc:
        raise ApiError(
            404, ErrorCode.SESSION_NOT_FOUND, "This user has no login with this ID"
        ) from exc
