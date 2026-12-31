"""
Login for the admin portal: /auth/browser/login, /refresh and /logout.

The refresh token is only ever in an HttpOnly cookie, which the page's scripts
can't read. The page keeps the access token in memory.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Request, Response

from rag_shared.api.clients import client_info
from rag_shared.api.errors import ErrorCode, error_responses, not_logged_in
from rag_shared.api.schemas import AccessTokenResponse, LoginRequest
from rag_shared.api.versioning import V1_PREFIX
from rag_shared.auth.service import TokenPair, log_in, log_out_with_refresh_token, refresh_login

from ..dependencies import AdminTools, Tools, limit_logins, require_portal_origin

router = APIRouter(prefix="/auth/browser", dependencies=[Depends(require_portal_origin)])

COOKIE = "refresh_token"
COOKIE_PATH = f"{V1_PREFIX}/auth/browser"

RefreshCookie = Annotated[str | None, Cookie(alias=COOKIE, include_in_schema=False)]


def _errors(unauthorized: ErrorCode, codes: dict[int, list[ErrorCode]] | None = None) -> dict:
    return error_responses(
        {
            401: [unauthorized],
            403: [ErrorCode.ORIGIN_NOT_ALLOWED],
            503: [ErrorCode.DATABASE_UNAVAILABLE],
            **(codes or {}),
        }
    )


@router.post(
    "/login",
    response_model=AccessTokenResponse,
    dependencies=[Depends(limit_logins("login"))],
    responses=_errors(
        ErrorCode.INVALID_CREDENTIALS,
        {
            429: [ErrorCode.RATE_LIMITED],
            503: [ErrorCode.SERVER_BUSY, ErrorCode.DATABASE_UNAVAILABLE],
        },
    ),
)
def login(body: LoginRequest, request: Request, response: Response, tools: Tools) -> dict:
    """Admins only. Everyone else gets the same answer as for a wrong password."""

    pair = log_in(
        tools.db_engine, tools.access_tokens, body.email, body.password, client_info(request)
    )

    if pair is None:
        raise not_logged_in(ErrorCode.INVALID_CREDENTIALS, "Invalid email or password")

    return _token_response(pair, tools, response)


@router.post(
    "/refresh",
    response_model=AccessTokenResponse,
    dependencies=[Depends(limit_logins("refresh"))],
    responses=_errors(ErrorCode.INVALID_TOKEN, {429: [ErrorCode.RATE_LIMITED]}),
)
def refresh(response: Response, tools: Tools, refresh_token: RefreshCookie = None) -> dict:
    """Uses the cookie and replaces it. Never send two at once: that looks like theft."""

    pair = (
        refresh_login(tools.db_engine, tools.access_tokens, refresh_token)
        if refresh_token
        else None
    )

    # The cookie stays: deleting it here could hit the one of a newer login in another tab.
    if pair is None:
        raise not_logged_in(ErrorCode.INVALID_TOKEN, "Not logged in, or the login has ended")

    return _token_response(pair, tools, response)


def _token_response(pair: TokenPair, tools: AdminTools, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(
        COOKIE,
        pair.refresh_token,
        max_age=pair.refresh_expires_in,
        path=COOKIE_PATH,
        secure=True,
        httponly=True,
        samesite="strict",
    )

    return {
        "access_token": pair.access_token,
        "expires_in": int(tools.access_tokens.lifetime.total_seconds()),
    }


@router.post("/logout", status_code=204, responses=_errors(ErrorCode.INVALID_TOKEN))
def logout(response: Response, tools: Tools, refresh_token: RefreshCookie = None) -> None:
    """Needs only the cookie, so it also works when the access token has expired."""

    if refresh_token:
        log_out_with_refresh_token(tools.db_engine, tools.access_tokens, refresh_token)

    response.delete_cookie(
        COOKIE, path=COOKIE_PATH, secure=True, httponly=True, samesite="strict"
    )
