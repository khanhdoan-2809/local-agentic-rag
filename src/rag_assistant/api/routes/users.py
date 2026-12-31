"""Your own account: GET /users/me and POST /users/me/password."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from rag_shared.api.errors import ApiError, ErrorCode, error_responses
from rag_shared.api.schemas import ChangePasswordRequest, ProfileResponse
from rag_shared.auth.password_change import ChangeRefused, change_own_password
from rag_shared.auth.service import forget_logins, get_user
from rag_shared.db import User

from .. import dependencies
from ..dependencies import CurrentPrincipal

router = APIRouter(prefix="/users/me")


@router.get(
    "",
    response_model=ProfileResponse,
    responses=error_responses({503: [ErrorCode.DATABASE_UNAVAILABLE]}),
)
def profile(principal: CurrentPrincipal) -> User:
    engine, _ = dependencies.login_tools()
    return get_user(engine, principal.user_id)


@router.post(
    "/password",
    status_code=204,
    dependencies=[Depends(dependencies.limit_logins("login"))],
    responses=error_responses(
        {
            400: [ErrorCode.INVALID_CREDENTIALS],
            403: [ErrorCode.PERMISSION_DENIED],
            429: [ErrorCode.RATE_LIMITED],
            503: [ErrorCode.SERVER_BUSY, ErrorCode.DATABASE_UNAVAILABLE],
        }
    ),
)
def change_password(body: ChangePasswordRequest, principal: CurrentPrincipal) -> None:
    """
    Ends your other logins. This one stays.

    403 for an admin: chat may not write an admin's password, so change it in the portal.
    """

    engine, tokens = dependencies.login_tools()
    result = change_own_password(
        engine, tokens.audience, principal, body.current_password, body.new_password
    )

    if result is ChangeRefused.NOT_HERE:
        raise ApiError(
            403, ErrorCode.PERMISSION_DENIED, "Admins change their password in the admin portal"
        )

    # Not a 401: the login itself is fine, so clients must not throw it away.
    if result is ChangeRefused.WRONG_PASSWORD:
        raise ApiError(400, ErrorCode.INVALID_CREDENTIALS, "The current password is wrong")

    assert isinstance(result, list)
    forget_logins(dependencies.get_application().auth_cache, tokens.audience, result)
