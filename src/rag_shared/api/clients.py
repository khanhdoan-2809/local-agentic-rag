"""Who sends a request: the address, and what the user may do.

Behind a proxy, uvicorn puts the browser's address here, but only when the caller is
listed in FORWARDED_ALLOW_IPS. X-Forwarded-For from anyone else is ignored.
"""

from __future__ import annotations

import logging

from fastapi import Request

from ..auth.permissions import Permission, Principal
from ..auth.sessions import ClientInfo
from ..interfaces import RateLimit
from ..observability import log_fields
from .errors import ApiError, ErrorCode, too_many_requests

logger = logging.getLogger("rag_shared.api")

MAX_USER_AGENT_CHARS = 300


def client_info(request: Request) -> ClientInfo:
    user_agent = request.headers.get("User-Agent")

    return ClientInfo(
        ip=request.client.host if request.client else None,
        user_agent=user_agent[:MAX_USER_AGENT_CHARS] if user_agent else None,
    )


def limit_by_address(limiter: RateLimit, action: str, request: Request) -> None:
    """Each action has its own count, so failed logins can't use up the refreshes."""

    ip = client_info(request).ip
    limit = limiter.check(f"{action}:{ip}")

    if not limit.allowed:
        logger.warning(
            "Login rate limit exceeded",
            extra=log_fields(action=action, ip=ip, retry_after=limit.retry_after),
        )
        raise too_many_requests(limit)


def check_permission(principal: Principal, permission: Permission) -> None:
    if not principal.can(permission):
        raise ApiError(
            status_code=403,
            code=ErrorCode.PERMISSION_DENIED,
            detail="You don't have permission to do this",
        )
