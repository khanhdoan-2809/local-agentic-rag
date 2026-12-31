"""
Probes and scrapes: /health (liveness), /ready (readiness), /metrics (Prometheus).

They need no login, so they say little. GET /status has the details.
"""

from __future__ import annotations

import json
import logging
import urllib.request

from fastapi import APIRouter, Response
from fastapi.responses import JSONResponse

from rag_shared.db import database_is_up
from rag_shared.observability import log_fields, render_metrics

from .. import dependencies

logger = logging.getLogger("rag_assistant.api")

router = APIRouter()


@router.get("/health")
async def health() -> dict:
    """Liveness: needs no thread, so it is never stuck behind chats."""

    return {"status": "ok"}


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
        checks["vector_store"] = "ok" if application.store.count() else "empty"
    except Exception as exc:
        checks["vector_store"] = "error"
        _log_failure("vector_store", exc)

    if settings.llm_provider == "bedrock":
        try:
            import boto3

            found = boto3.Session().get_credentials() is not None
            checks["llm"] = "ok" if found else "no AWS credentials"
        except Exception as exc:
            checks["llm"] = "error"
            _log_failure("llm", exc)
    else:
        try:
            url = f"{settings.ollama_base_url.rstrip('/')}/models"
            with urllib.request.urlopen(url, timeout=3) as resp:
                names = [m["id"] for m in json.load(resp).get("data", [])]
            checks["llm"] = "ok" if settings.ollama_model in names else "model not pulled"
        except Exception as exc:
            checks["llm"] = "unreachable"
            _log_failure("llm", exc)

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
        and checks["database"] == "ok"
        and checks["warmup"] not in ("pending", "running")
    )
    return JSONResponse(status_code=200 if ok else 503, content={"ready": ok, **checks})


def _log_failure(check: str, exc: Exception) -> None:
    """The reason goes to the log, not to the caller: it can hold addresses and paths."""

    logger.warning(
        "Not ready", extra=log_fields(check=check, error=f"{type(exc).__name__}: {exc}")
    )
