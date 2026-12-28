"""Probes and scrapes: /health (liveness), /ready (readiness), /metrics (Prometheus)."""

from __future__ import annotations

import json
import urllib.request

from fastapi import APIRouter, Response
from fastapi.responses import JSONResponse

from rag_shared.db import database_is_up
from rag_shared.observability import render_metrics

from .. import dependencies

router = APIRouter()


@router.get("/health")
async def health() -> dict:
    """Liveness: answers from memory only, so it is never stuck behind chats."""

    application = dependencies.get_application()

    return {
        "status": "ok",
        # The in-memory index, not a database query: async code must not block.
        "indexed_chunks": application.retriever.chunk_count,
        "embedding_model": (
            application.settings.embedding_model
        ),
        "chat_model": (
            application.settings.chat_model
        ),
    }


@router.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    body, content_type = render_metrics()

    return Response(content=body, media_type=content_type)


@router.get("/ready")
def ready() -> JSONResponse:
    application = dependencies.get_application()
    settings = application.settings
    checks: dict = {}

    try:
        checks["indexed_chunks"] = application.store.count()
        checks["vector_store"] = "ok"
    except Exception as exc:
        checks["vector_store"] = f"error: {exc}"

    if settings.llm_provider == "bedrock":
        try:
            import boto3

            found = boto3.Session().get_credentials() is not None
            checks["llm"] = "ok" if found else "no AWS credentials"
        except Exception as exc:
            checks["llm"] = f"error: {exc}"
    else:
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

    if application.db_engine is None:
        checks["database"] = "off"
    else:
        checks["database"] = "ok" if database_is_up(application.db_engine) else "unreachable"

    # Not ready while the models are still loading. "failed" does not block:
    # the checks above (or the logs) show what is wrong.
    checks["warmup"] = getattr(application, "warmup_status", "off")

    ok = (
        checks["vector_store"] == "ok"
        and checks["llm"] == "ok"
        and checks.get("indexed_chunks", 0) > 0
        and checks["database"] == "ok"
        and checks["warmup"] not in ("pending", "running")
    )
    return JSONResponse(status_code=200 if ok else 503, content={"ready": ok, **checks})
