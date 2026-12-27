"""POST /auth/login and POST /auth/logout."""

from __future__ import annotations

from fastapi import APIRouter, Response

from ...auth.service import forget_login, log_in, log_out
from .. import dependencies
from ..dependencies import CurrentPrincipal
from ..errors import ApiError, ErrorCode, error_responses
from ..schemas import LoginRequest, LoginResponse

router = APIRouter(prefix="/auth")


@router.post(
    "/login",
    response_model=LoginResponse,
    responses=error_responses(
        {
            401: [ErrorCode.INVALID_CREDENTIALS],
            503: [ErrorCode.DATABASE_UNAVAILABLE],
        }
    ),
)
def login(body: LoginRequest, response: Response) -> dict:
    engine, tokens = dependencies.login_tools()
    token = log_in(engine, tokens, body.email, body.password)

    if token is None:
        raise ApiError(
            status_code=401,
            code=ErrorCode.INVALID_CREDENTIALS,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    response.headers["Cache-Control"] = "no-store"

    return {"access_token": token, "expires_in": int(tokens.lifetime.total_seconds())}


@router.post(
    "/logout",
    status_code=204,
    responses=error_responses(
        {
            401: [ErrorCode.INVALID_TOKEN],
            503: [ErrorCode.DATABASE_UNAVAILABLE],
        }
    ),
)
def logout(principal: CurrentPrincipal) -> None:
    engine, tokens = dependencies.login_tools()
    log_out(engine, principal.session_id)
    forget_login(
        dependencies.get_application().auth_cache, tokens.audience, principal.session_id
    )
