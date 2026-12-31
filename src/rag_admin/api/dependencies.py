"""What the admin API's routes share. No models, no Redis."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Engine

from rag_shared.api.clients import check_permission, client_info, limit_by_address
from rag_shared.api.errors import ApiError, ErrorCode, not_logged_in
from rag_shared.auth.permissions import Permission, Principal
from rag_shared.auth.service import find_principal
from rag_shared.auth.tokens import AccessTokens
from rag_shared.db import create_db_engine
from rag_shared.db.audit import Actor
from rag_shared.interfaces import RateLimit
from rag_shared.rate_limit import MemoryRateLimiter

from ..config import Settings


@dataclass(frozen=True, slots=True)
class AdminTools:
    db_engine: Engine
    access_tokens: AccessTokens
    origin: str
    login_limiter: RateLimit
    setup_lifetime: timedelta = timedelta(hours=24)


@lru_cache(maxsize=1)
def admin_tools() -> AdminTools:
    """Raises when a setting is missing. The app calls it at the start."""

    settings = Settings.from_env()
    engine = create_db_engine(settings.database_url)

    if engine is None or not settings.admin_origin:
        raise ValueError("The admin API needs DATABASE_URL and ADMIN_ORIGIN")

    return AdminTools(
        db_engine=engine,
        access_tokens=AccessTokens(settings.jwt_secret, audience="admin"),
        origin=settings.admin_origin,
        # In memory: the admin API is one process, and it has no Redis.
        login_limiter=MemoryRateLimiter(settings.login_rate_limit_per_minute),
        setup_lifetime=timedelta(hours=settings.setup_token_hours),
    )


Tools = Annotated[AdminTools, Depends(admin_tools)]


def require_portal_origin(request: Request, tools: Tools) -> None:
    """
    For the routes that use the cookie. Browsers send it by themselves, so
    another website could otherwise use them in the admin's name.
    """

    if request.headers.get("Origin") != tools.origin:
        raise ApiError(
            status_code=403,
            code=ErrorCode.ORIGIN_NOT_ALLOWED,
            detail="Only the admin portal may call this",
        )


def limit_logins(action: str) -> Callable[[Request, AdminTools], None]:
    """At most LOGIN_RATE_LIMIT_PER_MINUTE of this action per address."""

    def check(request: Request, tools: Tools) -> None:
        limit_by_address(tools.login_limiter, action, request)

    return check


bearer_token = HTTPBearer(
    auto_error=False, description="Access token from POST /auth/browser/login"
)


def current_principal(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(bearer_token)],
    tools: Tools,
) -> Principal:
    principal = (
        find_principal(tools.db_engine, tools.access_tokens, credentials.credentials)
        if credentials
        else None
    )

    if principal is None:
        raise not_logged_in(ErrorCode.INVALID_TOKEN, "Not logged in, or the login has ended")

    return principal


CurrentPrincipal = Annotated[Principal, Depends(current_principal)]


def require_permission(permission: Permission) -> Callable[[Principal], None]:
    def check(principal: CurrentPrincipal) -> None:
        check_permission(principal, permission)

    return check


def current_actor(request: Request, principal: CurrentPrincipal) -> Actor:
    """For the audit log."""

    return Actor(principal.user_id, client_info(request).ip)


CurrentActor = Annotated[Actor, Depends(current_actor)]
