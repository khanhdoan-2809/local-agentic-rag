"""
Dependencies the routes share: who is calling, the rate limit, chat slots.

They run before an endpoint, like middleware for selected routes.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Engine

from ..application import Application
from ..auth.permissions import Permission, Principal
from ..auth.service import find_principal_cached
from ..auth.tokens import AccessTokens
from ..observability import log_fields, record_chat_failure
from .errors import ApiError, ErrorCode

logger = logging.getLogger("rag_assistant.api")

# Sent with a 503 when every chat slot is taken. Chats take seconds to
# minutes, so a short wait is enough for a slot to free up.
BUSY_RETRY_AFTER_SECONDS = 5


@lru_cache(maxsize=1)
def get_application() -> Application:
    """
    The one Application of this process, built on first use.

    Tests and tools/stub_server.py replace this function on THIS module. So
    call it as `dependencies.get_application()`, never through
    `from .dependencies import get_application`: that copies the name, and
    the copy keeps pointing at the real Application.
    """

    return Application()


def authenticate(principal: CurrentPrincipal) -> str:
    """The user's ID. It owns their chats and jobs, and counts for the rate limit."""

    return str(principal.user_id)


def require_client(
    client: str = Depends(authenticate),
) -> str:
    """
    Authenticate the caller, then apply the per-client rate limit.

    Returns the user's ID (used to scope chat sessions and jobs).
    Runs before the endpoint, like middleware for selected routes:
    /health, /ready and /metrics never reach it, so they are never limited.
    """

    application = get_application()

    # After auth: bad tokens get a 401 and are never counted.
    limit = application.rate_limiter.check(client)

    if not limit.allowed:
        logger.info(
            "Rate limit exceeded",
            extra=log_fields(client=client, limit=limit.limit, retry_after=limit.retry_after),
        )

        raise ApiError(
            status_code=429,
            code=ErrorCode.RATE_LIMITED,
            detail=f"Rate limit exceeded: {limit.limit} requests per minute",
            headers={"Retry-After": str(limit.retry_after)},
        )

    return client


Client = Annotated[str, Depends(require_client)]

# Auth without the rate limit: for cheap reads a client repeats on purpose
# (polling a job), which must not use up the budget for chats and ingests.
Authenticated = Annotated[str, Depends(authenticate)]


async def require_chat_slot() -> AsyncIterator[None]:
    """
    Take one of the MAX_CONCURRENT_CHATS slots for this request, or refuse.

    Async on purpose: the check and the 503 need no thread, so a server
    whose threads are all busy can still say "busy" at once. The slot is
    given back after the endpoint finishes, whether it succeeded or failed.
    """

    slots = get_application().chat_slots

    if not slots.try_acquire():
        record_chat_failure("busy")

        logger.warning(
            "Chat refused: server busy",
            extra=log_fields(max_concurrent_chats=slots.limit),
        )

        raise ApiError(
            status_code=503,
            code=ErrorCode.SERVER_BUSY,
            detail=f"Server busy: {slots.limit} chats already running. Retry shortly.",
            headers={"Retry-After": str(BUSY_RETRY_AFTER_SECONDS)},
        )

    try:
        yield
    finally:
        slots.release()


# After Client in a signature: auth and the rate limit run first.
ChatSlot = Annotated[None, Depends(require_chat_slot)]

bearer_token = HTTPBearer(auto_error=False,
                          description="Access token from POST /auth/login")


def login_tools() -> tuple[Engine, AccessTokens]:
    application = get_application()

    if application.db_engine is None or application.access_tokens is None:
        raise ApiError(
            status_code=503,
            code=ErrorCode.DATABASE_UNAVAILABLE,
            detail="Login is off: DATABASE_URL is not set.",
        )

    return application.db_engine, application.access_tokens


def current_principal(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(bearer_token)],
) -> Principal:
    engine, access_tokens = login_tools()
    principal = (
        find_principal_cached(
            get_application().auth_cache, engine, access_tokens, credentials.credentials
        )
        if credentials
        else None
    )

    if principal is None:
        raise ApiError(
            status_code=401,
            code=ErrorCode.INVALID_TOKEN,
            detail="Not logged in, or the login has ended",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return principal


CurrentPrincipal = Annotated[Principal, Depends(current_principal)]


def require_permission(permission: Permission) -> Callable[[Principal], None]:
    def check(principal: CurrentPrincipal) -> None:
        if not principal.can(permission):
            raise ApiError(
                status_code=403,
                code=ErrorCode.PERMISSION_DENIED,
                detail="You don't have permission to do this",
            )

    return check
