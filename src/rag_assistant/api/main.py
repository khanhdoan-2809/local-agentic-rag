"""
The FastAPI app: startup and shutdown, request logging and metrics, routers.

The endpoints live in api/routes/, the dependencies they share in
api/dependencies.py, the bodies in api/schemas.py, the error format in
api/errors.py and the API versions in api/versioning.py.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from functools import cache
from typing import Any

from fastapi import FastAPI, Request

from ..application import Application
from ..config import Settings
from ..jobs import QueueStatsSampler
from ..observability import (
    bounded_method,
    bounded_route,
    clean_request_id,
    end_request,
    get_timings,
    log_fields,
    record_http_request,
    setup_logging,
    start_request,
)
from . import dependencies
from .errors import install_error_handlers, use_problem_media_type
from .routes import auth, chat, conversations, health, ingest, jobs
from .versioning import (
    LEGACY_PREFIX,
    V1_PREFIX,
    deprecation_headers,
    is_legacy,
    version_prefix,
)

# One logger name for the whole HTTP layer, as before the split into files:
# tests capture the API's logs by this name.
logger = logging.getLogger("rag_assistant.api")

# Docker checks /health every 30 s and Prometheus scrapes /metrics every 15 s:
# log them only at DEBUG to keep the logs readable.
QUIET_PATHS = {"/health", "/metrics"}

# Not counted in the HTTP metrics: scrapes would drown out real traffic.
UNMEASURED_PATHS = {"/metrics"}

# On shutdown in thread mode, how long the API waits for the job the ingest
# worker is running. A deploy sends SIGTERM and Docker kills the container
# after stop_grace_period (2m in deploy/compose.prod.yml): wait almost that
# long, leaving ~10 s for the rest of the shutdown.
WORKER_STOP_WAIT_SECONDS = 110


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = Settings.from_env()
    setup_logging(settings.log_level)

    logger.info(
        "API starting",
        extra=log_fields(
            log_level=settings.log_level,
            chat_model=settings.chat_model,
            rate_limit_per_minute=settings.rate_limit_per_minute,
        ),
    )

    # Build the app before serving: no first request pays for it, and two
    # early requests (e.g. a health check and a chat) can't both build it.
    application = await asyncio.to_thread(dependencies.get_application)

    if application.settings.warmup_on_startup:
        # In the background, so /health answers while the models load.
        threading.Thread(
            target=application.warm_up,
            name="model-warmup",
            daemon=True,
        ).start()

    stop_worker = threading.Event()
    worker = _start_ingest_worker(application, stop_worker)

    # Queue depth, age and worker heartbeat for /metrics, read from Redis in
    # this thread so /metrics itself never waits on Redis. In every mode: the
    # state must stay visible when the worker is dead.
    stop_sampler = threading.Event()
    sampler = QueueStatsSampler(application.job_queue).start(stop_sampler)

    yield

    logger.info("API stopping")

    stop_sampler.set()
    await asyncio.to_thread(sampler.join, 2)

    # The worker finishes its current job first. Wait for it in a thread, so
    # the event loop stays free meanwhile. A job cut off anyway (it ran past
    # the wait, or Docker killed the container) stays claimed and is put back
    # in the queue at the next start.
    stop_worker.set()

    if worker is not None:
        await asyncio.to_thread(worker.join, WORKER_STOP_WAIT_SECONDS)

        if worker.is_alive():
            logger.warning(
                "Ingest worker still busy at shutdown: its job runs again at the next start"
            )


def _api_processes() -> int:
    """How many API processes uvicorn starts (it reads WEB_CONCURRENCY)."""
    try:
        return int(os.getenv("WEB_CONCURRENCY", "1"))
    except ValueError:
        return 1


def _start_ingest_worker(
    application: Application, stop: threading.Event
) -> threading.Thread | None:
    """
    INGEST_WORKER=thread: run the ingest worker in this process, in the
    background. INGEST_WORKER=external: a separate `local-rag worker` does.

    Refuses to start in a setup that would break the one-writer rule.
    """

    settings = application.settings

    if settings.ingest_worker == "external":

        if not settings.redis_url:
            raise RuntimeError(
                "INGEST_WORKER=external needs REDIS_URL: the API and the worker "
                "share the job queue through Redis."
            )

        return None

    if _api_processes() > 1:
        raise RuntimeError(
            "INGEST_WORKER=thread starts an ingest worker in EVERY API process, "
            "but embedded Chroma allows only one writer. With WEB_CONCURRENCY > 1, "
            "set INGEST_WORKER=external and run one `local-rag worker`."
        )

    thread = threading.Thread(
        target=application.ingest_worker.run,
        args=(stop,),
        name="ingest-worker",
        daemon=True,
    )
    thread.start()
    return thread


# The version of the CONTRACT (docs/openapi.json), not of the app: raise the
# minor number when something is added. A breaking change is a new URL prefix.
CONTRACT_VERSION = "1.3.0"


class RagAPI(FastAPI):

    def openapi(self) -> dict[str, Any]:
        if self.openapi_schema is None:
            use_problem_media_type(super().openapi())

        return super().openapi()


app = RagAPI(
    title="Local Agentic RAG API",
    description=(
        "Local document search and grounded chat "
        "powered by Ollama."
    ),
    version=CONTRACT_VERSION,
    lifespan=lifespan,
)

# How FastAPI runs endpoints, and why it matters here:
# - `async def` runs on the event loop: no thread needed, but it must never
#   block (no slow I/O, no model calls).
# - `def` runs in a shared pool of 40 threads. Chat must be `def`: the agent
#   makes blocking LLM calls. A long chat holds its thread the whole time.
# So /health and /metrics are `async def` and do no blocking work: they keep
# answering even when every thread is busy with chats.
API_ROUTERS = (ingest.router, jobs.router, chat.router, conversations.router)
V1_ONLY_ROUTERS = (auth.router,)

# Probes and scrapes have no version: Docker and Prometheus call fixed paths.
app.include_router(health.router)

for router in API_ROUTERS:
    app.include_router(router, prefix=V1_PREFIX)
    # The old paths: still served, but not in the contract for new clients.
    app.include_router(router, prefix=LEGACY_PREFIX, include_in_schema=False)

for router in V1_ONLY_ROUTERS:
    app.include_router(router, prefix=V1_PREFIX)

install_error_handlers(app)


def _elapsed_ms(started: float) -> float:

    return round((time.perf_counter() - started) * 1000, 1)


@cache
def _known_routes() -> frozenset[str]:
    # FastAPI keeps each included router as ONE entry in app.routes, without
    # its paths, so read them from the routers as well. Missing here, a route's
    # metrics would all be labelled "other".
    mounted = [("", app.routes), ("", health.router.routes)]

    for router in API_ROUTERS:
        mounted += [(V1_PREFIX, router.routes), (LEGACY_PREFIX, router.routes)]

    for router in V1_ONLY_ROUTERS:
        mounted.append((V1_PREFIX, router.routes))

    # getattr, not hasattr: the type checker can't narrow BaseRoute on hasattr.
    return frozenset(
        prefix + path
        for prefix, routes in mounted
        for route in routes
        if isinstance(path := getattr(route, "path", None), str)
    )


def _route_template(request: Request) -> str | None:
    """The matched route with its version, e.g. "/api/v1/jobs/{job_id}"."""

    path = getattr(request.scope.get("route"), "path", None)

    if path is None:
        return None

    # The route object knows only "/jobs/{job_id}". Without the prefix, old and
    # new paths would share one metrics label, and nobody could see whether the
    # old ones are still used.
    return version_prefix(request.url.path) + path


def _record_metrics(request: Request, status: int, started: float) -> None:

    # The matched route's template, not the raw URL: one label for every job
    # ID, so the metric's series stay bounded.
    path = _route_template(request) or request.url.path

    if path in UNMEASURED_PATHS:
        return

    record_http_request(
        method=bounded_method(request.method),
        route=bounded_route(path, _known_routes()),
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
        _record_metrics(request, 500, started)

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

        _record_metrics(request, response.status_code, started)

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
