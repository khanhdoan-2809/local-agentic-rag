"""/health and /ready, without a login."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from rag_shared.db import database_is_up

from ..dependencies import Tools

router = APIRouter()


@router.get("/health")
async def health() -> dict:
    """Not the database: restarting this API would not bring it back."""

    return {"status": "ok"}


@router.get("/ready")
def ready(tools: Tools) -> JSONResponse:
    up = database_is_up(tools.db_engine)

    return JSONResponse(
        status_code=200 if up else 503,
        content={"ready": up, "database": "ok" if up else "unreachable"},
    )
