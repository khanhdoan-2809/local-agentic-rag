"""GET /status: what this server runs, for the sidebar of the web UI."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from rag_shared.api.errors import ErrorCode, error_responses

from .. import dependencies
from ..schemas import StatusResponse

router = APIRouter()


@router.get(
    "/status",
    response_model=StatusResponse,
    dependencies=[Depends(dependencies.current_principal)],
    responses=error_responses({503: [ErrorCode.DATABASE_UNAVAILABLE]}),
)
def status() -> dict:
    application = dependencies.get_application()

    return {
        "indexed_chunks": application.retriever.chunk_count,
        "chat_model": application.settings.chat_model,
        "embedding_model": application.settings.embedding_model,
    }
