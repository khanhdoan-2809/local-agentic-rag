from __future__ import annotations

import json
import urllib.request
import uuid
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Security
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, Field

from .application import Application
from .security import identify_client

app = FastAPI(
    title="Local Agentic RAG API",
    description=(
        "Local document search and grounded chat "
        "powered by Ollama."
    ),
    version="0.1.0",
)


@lru_cache(maxsize=1)
def get_application() -> Application:

    return Application()


# Adds an "Authorize" button to /docs, and reads the X-API-Key header.
# auto_error=False: we raise our own 401 so the message is consistent.
api_key_header = APIKeyHeader(
    name="X-API-Key",
    auto_error=False,
    description="API key from the API_KEYS setting",
)


def require_client(
    api_key: str | None = Security(api_key_header),
) -> str:
    """
    Authenticate the caller.

    Returns the client name (used to scope chat sessions).
    Runs before the endpoint, like middleware for selected routes.
    """

    application = get_application()

    if application.api_keys:

        client = identify_client(application.api_keys, api_key)

        if client is None:
            raise HTTPException(
                status_code=401,
                detail="Missing or invalid API key",
                headers={"WWW-Authenticate": "ApiKey"},
            )

    else:
        # Authentication is off (API_KEYS empty): local development only.
        client = "anonymous"

    return client


Client = Annotated[str, Depends(require_client)]


class ChatRequest(BaseModel):

    message: str = Field(
        min_length=1,
        max_length=4000
    )

    session_id: str | None = Field(
        default=None,
        max_length=100
    )


class IngestRequest(BaseModel):

    relative_path: str = Field(
        default=".",
        max_length=500
    )


@app.get("/health")
def health() -> dict:

    application = get_application()

    return {
        "status": "ok",
        "indexed_chunks": application.store.count(),
        "embedding_model": (
            application.settings.embedding_model
        ),
        "chat_model": (
            application.settings.ollama_model
        ),
    }


@app.post("/api/ingest")
def ingest(
    request: IngestRequest,
    client: Client,
) -> dict:

    application = get_application()

    root = application.settings.documents_path.resolve()

    target = (
        root / request.relative_path
    ).resolve()

    if target != root and root not in target.parents:

        raise HTTPException(
            status_code=400,
            detail="Path must be inside data/documents"
        )

    try:

        summary = application.ingestion.ingest(
            target
        )

        return {
            **summary,
            "indexed_chunks_total": (
                application.store.count()
            )
        }

    except FileNotFoundError as exc:

        raise HTTPException(
            status_code=404,
            detail="Document path was not found"
        ) from exc

    except Exception as exc:

        raise HTTPException(
            status_code=500,
            detail=str(exc)
        ) from exc


@app.post("/api/chat")
def chat(
    request: ChatRequest,
    client: Client,
) -> dict:

    application = get_application()

    # Sessions are scoped to the client: another API key that guesses or
    # steals this session_id still cannot read this conversation.
    session_id = request.session_id or str(uuid.uuid4())

    try:

        result = application.agent.run(
            request.message,
            f"{client}:{session_id}"
        )

        return {
            "answer": result.answer,

            "session_id": session_id,

            "activities": [
                {
                    "action": item.action,
                    "query": item.query,
                    "result_count": item.result_count,
                    "detail": item.detail,
                }
                for item in result.activities
            ],

            "sources": [
                {
                    "chunk_id": item.chunk_id,
                    "source": item.source,
                    "page": item.page,
                    "score": item.score,
                }
                for item in result.sources
            ],
        }

    except ValueError as exc:

        raise HTTPException(
            status_code=400,
            detail=str(exc)
        ) from exc

    except Exception as exc:

        raise HTTPException(
            status_code=502,
            detail=f"Local RAG request failed: {exc}"
        ) from exc


@app.get("/ready")
def ready() -> JSONResponse:
    application = get_application()
    settings = application.settings
    checks: dict = {}

    try:
        checks["indexed_chunks"] = application.store.count()
        checks["vector_store"] = "ok"
    except Exception as exc:
        checks["vector_store"] = f"error: {exc}"

    try:
        url = f"{settings.ollama_base_url.rstrip('/')}/models"
        with urllib.request.urlopen(url, timeout=3) as resp:
            names = [m["id"] for m in json.load(resp).get("data", [])]
        checks["llm"] = (
            "ok" if settings.ollama_model in names
            else f"model {settings.ollama_model!r} not pulled"
        )
    except Exception as exc:
        checks["llm"] = f"unreachable: {exc}"

    ok = (
        checks["vector_store"] == "ok"
        and checks["llm"] == "ok"
        and checks.get("indexed_chunks", 0) > 0
    )
    return JSONResponse(status_code=200 if ok else 503, content={"ready": ok, **checks})