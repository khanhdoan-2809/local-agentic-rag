"""Login for the chat page. See rag_shared/api/browser_login.py."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Request, Response

from rag_shared.api import browser_login
from rag_shared.api.clients import client_info
from rag_shared.api.errors import ErrorCode, not_logged_in
from rag_shared.api.schemas import AccessTokenResponse, LoginRequest
from rag_shared.auth.service import (
    forget_logins,
    log_in,
    log_out_with_refresh_token,
    refresh_login,
)

from .. import dependencies

router = APIRouter(
    prefix=browser_login.PREFIX, dependencies=[Depends(dependencies.require_chat_origin)]
)

COOKIE = browser_login.RefreshCookie("chat_refresh_token")

RefreshToken = Annotated[str | None, Cookie(alias=COOKIE.name, include_in_schema=False)]


@router.post(
    "/login",
    response_model=AccessTokenResponse,
    dependencies=[Depends(dependencies.limit_logins)],
    responses=browser_login.LOGIN_ERRORS,
)
def login(body: LoginRequest, request: Request, response: Response) -> dict:
    """Like POST /auth/login, but the refresh token goes into a cookie."""

    engine, tokens = dependencies.login_tools()
    pair = log_in(engine, tokens, body.email, body.password, client_info(request))

    if pair is None:
        raise not_logged_in(ErrorCode.INVALID_CREDENTIALS, "Invalid email or password")

    return COOKIE.token_response(pair, tokens, response)


@router.post(
    "/refresh",
    response_model=AccessTokenResponse,
    dependencies=[Depends(dependencies.limit_refreshes)],
    responses=browser_login.REFRESH_ERRORS,
)
def refresh(response: Response, refresh_token: RefreshToken = None) -> dict:
    """Uses the cookie and replaces it. Never send two at once: that looks like theft."""

    engine, tokens = dependencies.login_tools()
    cache = dependencies.get_application().auth_cache
    pair = refresh_login(engine, tokens, refresh_token, cache) if refresh_token else None

    # The cookie stays: deleting it here could hit the one of a newer login in another tab.
    if pair is None:
        raise not_logged_in(ErrorCode.INVALID_TOKEN, "Not logged in, or the login has ended")

    return COOKIE.token_response(pair, tokens, response)


@router.post("/logout", status_code=204, responses=browser_login.LOGOUT_ERRORS)
def logout(response: Response, refresh_token: RefreshToken = None) -> None:
    """Needs only the cookie, so it also works when the access token has expired."""

    engine, tokens = dependencies.login_tools()

    if refresh_token:
        ended = log_out_with_refresh_token(engine, tokens, refresh_token)
        forget_logins(dependencies.get_application().auth_cache, tokens.audience, ended)

    COOKIE.delete(response)
