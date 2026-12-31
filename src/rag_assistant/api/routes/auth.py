"""Login for the chat API: /auth/login, /refresh, /password-reset, /logout and /logout-all."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response

from rag_shared.api.clients import client_info
from rag_shared.api.errors import ErrorCode, error_responses, not_logged_in
from rag_shared.api.schemas import LoginRequest, PasswordTokenRequest
from rag_shared.auth.password_change import set_password_with_token
from rag_shared.auth.service import (
    TokenPair,
    forget_login,
    forget_logins,
    log_in,
    log_out,
    log_out_everywhere,
    refresh_login,
)
from rag_shared.auth.tokens import AccessTokens

from .. import dependencies
from ..dependencies import CurrentPrincipal
from ..schemas import LoginResponse, RefreshRequest

router = APIRouter(prefix="/auth")

ERRORS = error_responses(
    {
        401: [ErrorCode.INVALID_TOKEN],
        503: [ErrorCode.DATABASE_UNAVAILABLE],
    }
)

LIMITED_LOGIN = [Depends(dependencies.limit_logins("login"))]


def _limited_errors(unauthorized: ErrorCode) -> dict:
    return error_responses(
        {
            401: [unauthorized],
            429: [ErrorCode.RATE_LIMITED],
            503: [ErrorCode.SERVER_BUSY, ErrorCode.DATABASE_UNAVAILABLE],
        }
    )


@router.post(
    "/login",
    response_model=LoginResponse,
    dependencies=LIMITED_LOGIN,
    responses=_limited_errors(ErrorCode.INVALID_CREDENTIALS),
)
def login(body: LoginRequest, request: Request, response: Response) -> dict:
    """The same 401 for an unknown email, a wrong password, and a locked or disabled account."""

    engine, tokens = dependencies.login_tools()
    pair = log_in(engine, tokens, body.email, body.password, client_info(request))

    if pair is None:
        raise not_logged_in(ErrorCode.INVALID_CREDENTIALS, "Invalid email or password")

    return _token_response(pair, tokens, response)


@router.post(
    "/refresh",
    response_model=LoginResponse,
    dependencies=[Depends(dependencies.limit_logins("refresh"))],
    responses=error_responses(
        {
            401: [ErrorCode.INVALID_TOKEN],
            429: [ErrorCode.RATE_LIMITED],
            503: [ErrorCode.DATABASE_UNAVAILABLE],
        }
    ),
)
def refresh(body: RefreshRequest, response: Response) -> dict:
    engine, tokens = dependencies.login_tools()
    pair = refresh_login(
        engine, tokens, body.refresh_token, dependencies.get_application().auth_cache
    )

    if pair is None:
        raise not_logged_in(ErrorCode.INVALID_TOKEN, "Invalid refresh token")

    return _token_response(pair, tokens, response)


def _token_response(pair: TokenPair, tokens: AccessTokens, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"

    return {
        "access_token": pair.access_token,
        "expires_in": int(tokens.lifetime.total_seconds()),
        "refresh_token": pair.refresh_token,
        "refresh_expires_in": pair.refresh_expires_in,
    }


@router.post(
    "/password-reset",
    status_code=204,
    dependencies=LIMITED_LOGIN,
    responses=_limited_errors(ErrorCode.INVALID_TOKEN),
)
def password_reset(body: PasswordTokenRequest) -> None:
    """Choose a password with the token an admin gave you. It ends all your logins."""

    engine, tokens = dependencies.login_tools()
    ended = set_password_with_token(engine, tokens.audience, body.token, body.new_password)

    if ended is None:
        raise not_logged_in(ErrorCode.INVALID_TOKEN, "Invalid, used or expired token")

    forget_logins(dependencies.get_application().auth_cache, tokens.audience, ended)


@router.post("/logout", status_code=204, responses=ERRORS)
def logout(principal: CurrentPrincipal) -> None:
    engine, tokens = dependencies.login_tools()
    log_out(engine, principal.session_id)
    forget_login(
        dependencies.get_application().auth_cache, tokens.audience, principal.session_id
    )


@router.post("/logout-all", status_code=204, responses=ERRORS)
def logout_all(principal: CurrentPrincipal) -> None:
    """End all of the caller's logins: this one, other devices and the admin portal."""

    engine, tokens = dependencies.login_tools()

    ended = log_out_everywhere(engine, principal.user_id)
    forget_logins(dependencies.get_application().auth_cache, tokens.audience, ended)
