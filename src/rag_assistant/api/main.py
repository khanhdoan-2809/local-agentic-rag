"""
The chat API: startup and shutdown, routers. The admin API is api/admin_main.py.

The endpoints live in api/routes/, the dependencies they share in
api/dependencies.py, the bodies in api/schemas.py, the error format in
api/errors.py, the API versions in api/versioning.py, and request logging
and metrics in api/base.py.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from contextlib import asynccontextmanager
from functools import cache

from fastapi import FastAPI

from ..application import Application
from ..config import Settings
from ..jobs import QueueStatsSampler
from ..observability import log_fields, setup_logging
from . import dependencies
from .base import RagAPI, log_and_measure_requests, route_paths
from .errors import install_error_handlers
from .routes import auth, chat, conversations, health, ingest, jobs
from .versioning import LEGACY_PREFIX, V1_PREFIX

# One logger name for the whole HTTP layer, as before the split into files:
# tests capture the API's logs by this name.
logger = logging.getLogger("rag_assistant.api")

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
CONTRACT_VERSION = "1.4.0"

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


@cache
def _known_routes() -> frozenset[str]:
    # FastAPI keeps each included router as ONE entry in app.routes, without
    # its paths, so read them from the routers as well. Missing here, a route's
    # metrics would all be labelled "other".
    paths = route_paths(app) | route_paths(health.router)

    for router in API_ROUTERS:
        paths |= route_paths(router, V1_PREFIX) | route_paths(router, LEGACY_PREFIX)

    for router in V1_ONLY_ROUTERS:
        paths |= route_paths(router, V1_PREFIX)

    return frozenset(paths)


log_and_measure_requests(app, _known_routes)
