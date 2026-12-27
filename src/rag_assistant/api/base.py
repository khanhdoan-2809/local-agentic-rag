"""What the chat API and the admin API share: error docs, request IDs, logs and metrics."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, FastAPI, Request

from ..observability import (
    bounded_method,
    bounded_route,
    clean_request_id,
    end_request,
    get_timings,
    log_fields,
    record_http_request,
    start_request,
)
from .errors import use_problem_media_type
from .versioning import deprecation_headers, is_legacy, version_prefix

# One logger name for the whole HTTP layer: tests capture its logs by this name.
logger = logging.getLogger("rag_assistant.api")

# Docker checks /health every 30 s and Prometheus scrapes /metrics every 15 s:
# log them only at DEBUG to keep the logs readable.
QUIET_PATHS = {"/health", "/metrics"}

# Not counted in the HTTP metrics: scrapes would drown out real traffic.
UNMEASURED_PATHS = {"/metrics"}


class RagAPI(FastAPI):

    def openapi(self) -> dict[str, Any]:
        if self.openapi_schema is None:
            use_problem_media_type(super().openapi())

        return super().openapi()


def route_paths(router: FastAPI | APIRouter, prefix: str = "") -> set[str]:
    # getattr, not hasattr: the type checker can't narrow BaseRoute on hasattr.
    return {
        prefix + path
        for route in router.routes
        if isinstance(path := getattr(route, "path", None), str)
    }


def _elapsed_ms(started: float) -> float:

    return round((time.perf_counter() - started) * 1000, 1)


def _route_template(request: Request) -> str | None:
    """The matched route with its version, e.g. "/api/v1/jobs/{job_id}"."""

    path = getattr(request.scope.get("route"), "path", None)

    if path is None:
        return None

    # The route object knows only "/jobs/{job_id}". Without the prefix, old and
    # new paths would share one metrics label, and nobody could see whether the
    # old ones are still used.
    return version_prefix(request.url.path) + path


def log_and_measure_requests(app: FastAPI, known_routes: Callable[[], frozenset[str]]) -> None:
    """Give every request an ID, one log line and its metrics."""

    def record_metrics(request: Request, status: int, started: float) -> None:

        # The matched route's template, not the raw URL: one label for every job
        # ID, so the metric's series stay bounded.
        path = _route_template(request) or request.url.path

        if path in UNMEASURED_PATHS:
            return

        record_http_request(
            method=bounded_method(request.method),
            route=bounded_route(path, known_routes()),
            status=status,
            seconds=time.perf_counter() - started,
        )

    @app.middleware("http")
    async def log_requests(request: Request, call_next):
        request_id = clean_request_id(request.headers.get("X-Request-ID"))
        # For the crash handler, which runs after end_request() below.
        request.state.request_id = request_id
        tokens = start_request(request_id)
        started = time.perf_counter()

        try:
            response = await call_next(request)

        except Exception:
            record_metrics(request, 500, started)

            logger.exception(
                "Request crashed",
                extra=log_fields(
                    method=request.method,
                    path=request.url.path,
                    duration_ms=_elapsed_ms(started),
                ),
            )
            raise

        else:
            response.headers["X-Request-ID"] = request_id

            if is_legacy(request.url.path) and _route_template(request):
                response.headers.update(deprecation_headers(request.url.path))

            record_metrics(request, response.status_code, started)

            level = logging.DEBUG if request.url.path in QUIET_PATHS else logging.INFO

            logger.log(
                level,
                "Request completed",
                extra=log_fields(
                    method=request.method,
                    path=request.url.path,
                    status=response.status_code,
                    duration_ms=_elapsed_ms(started),
                    timings_ms=get_timings(),
                ),
            )

            return response

        finally:
            end_request(tokens)
