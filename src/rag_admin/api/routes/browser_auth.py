"""Login for the admin portal. See rag_shared/api/browser_login.py."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Request, Response

from rag_shared.api import browser_login
from rag_shared.api.clients import client_info
from rag_shared.api.errors import ErrorCode, not_logged_in
from rag_shared.api.schemas import AccessTokenResponse, LoginRequest
from rag_shared.auth.service import log_in, log_out_with_refresh_token, refresh_login

from ..dependencies import Tools, limit_logins, require_portal_origin

router = APIRouter(prefix=browser_login.PREFIX, dependencies=[Depends(require_portal_origin)])

COOKIE = browser_login.RefreshCookie("refresh_token")

RefreshToken = Annotated[str | None, Cookie(alias=COOKIE.name, include_in_schema=False)]


@router.post(
    "/login",
    response_model=AccessTokenResponse,
    dependencies=[Depends(limit_logins("login"))],
    responses=browser_login.LOGIN_ERRORS,
)
def login(body: LoginRequest, request: Request, response: Response, tools: Tools) -> dict:
    """Admins only. Everyone else gets the same answer as for a wrong password."""

    pair = log_in(
        tools.db_engine, tools.access_tokens, body.email, body.password, client_info(request)
    )

    if pair is None:
        raise not_logged_in(ErrorCode.INVALID_CREDENTIALS, "Invalid email or password")

    return COOKIE.token_response(pair, tools.access_tokens, response)


@router.post(
    "/refresh",
    response_model=AccessTokenResponse,
    dependencies=[Depends(limit_logins("refresh"))],
    responses=browser_login.REFRESH_ERRORS,
)
def refresh(response: Response, tools: Tools, refresh_token: RefreshToken = None) -> dict:
    """Uses the cookie and replaces it. Never send two at once: that looks like theft."""

    pair = (
        refresh_login(tools.db_engine, tools.access_tokens, refresh_token)
        if refresh_token
        else None
    )

    # The cookie stays: deleting it here could hit the one of a newer login in another tab.
    if pair is None:
        raise not_logged_in(ErrorCode.INVALID_TOKEN, "Not logged in, or the login has ended")

    return COOKIE.token_response(pair, tools.access_tokens, response)


@router.post("/logout", status_code=204, responses=browser_login.LOGOUT_ERRORS)
def logout(response: Response, tools: Tools, refresh_token: RefreshToken = None) -> None:
    """Needs only the cookie, so it also works when the access token has expired."""

    if refresh_token:
        log_out_with_refresh_token(tools.db_engine, tools.access_tokens, refresh_token)

    COOKIE.delete(response)
