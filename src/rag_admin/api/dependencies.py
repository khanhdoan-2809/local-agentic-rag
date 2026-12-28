"""What the admin API's routes share. No models, no Redis."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import Engine

from rag_shared.api.errors import ApiError, ErrorCode
from rag_shared.auth.tokens import AccessTokens
from rag_shared.db import create_db_engine

from ..config import Settings


@dataclass(frozen=True, slots=True)
class AdminTools:
    db_engine: Engine
    access_tokens: AccessTokens
    origin: str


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
