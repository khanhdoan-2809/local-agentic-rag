"""Your own account: /users/me and /users/me/password, and /auth/password-reset."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from rag_shared.api.errors import ApiError, ErrorCode, error_responses, not_logged_in
from rag_shared.api.schemas import (
    ChangePasswordRequest,
    PasswordTokenRequest,
    ProfileResponse,
)
from rag_shared.auth.password_change import (
    ChangeRefused,
    change_own_password,
    set_password_with_token,
)
from rag_shared.auth.service import get_user
from rag_shared.db import User

from ..dependencies import CurrentPrincipal, Tools, limit_logins

router = APIRouter()

LIMITED_LOGIN = [Depends(limit_logins("login"))]
BUSY_OR_DOWN = [ErrorCode.SERVER_BUSY, ErrorCode.DATABASE_UNAVAILABLE]


@router.get(
    "/users/me",
    response_model=ProfileResponse,
    responses=error_responses({503: [ErrorCode.DATABASE_UNAVAILABLE]}),
)
def profile(principal: CurrentPrincipal, tools: Tools) -> User:
    return get_user(tools.db_engine, principal.user_id)


@router.post(
    "/users/me/password",
    status_code=204,
    dependencies=LIMITED_LOGIN,
    responses=error_responses(
        {
            400: [ErrorCode.INVALID_CREDENTIALS],
            429: [ErrorCode.RATE_LIMITED],
            503: BUSY_OR_DOWN,
        }
    ),
)
def change_password(
    body: ChangePasswordRequest, principal: CurrentPrincipal, tools: Tools
) -> None:
    """Ends your other logins, in chat too. This one stays."""

    result = change_own_password(
        tools.db_engine,
        tools.access_tokens.audience,
        principal,
        body.current_password,
        body.new_password,
    )

    # Not a 401: the login itself is fine, so the portal must not throw it away.
    if isinstance(result, ChangeRefused):
        raise ApiError(400, ErrorCode.INVALID_CREDENTIALS, "The current password is wrong")


@router.post(
    "/auth/password-reset",
    status_code=204,
    dependencies=LIMITED_LOGIN,
    responses=error_responses(
        {401: [ErrorCode.INVALID_TOKEN], 429: [ErrorCode.RATE_LIMITED], 503: BUSY_OR_DOWN}
    ),
)
def password_reset(body: PasswordTokenRequest, tools: Tools) -> None:
    """Choose a password with the token an admin gave you. It ends all your logins."""

    ended = set_password_with_token(
        tools.db_engine, tools.access_tokens.audience, body.token, body.new_password
    )

    if ended is None:
        raise not_logged_in(ErrorCode.INVALID_TOKEN, "Invalid, used or expired token")
