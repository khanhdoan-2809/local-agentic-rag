from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import threading
import time
import urllib.request
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import cache, lru_cache
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request, Response, Security
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, Field
from redis.exceptions import RedisError

from .application import Application
from .config import Settings
from .jobs import Job, QueueStatsSampler
from .observability import (
    DeadlineExceeded,
    bounded_method,
    bounded_route,
    clean_request_id,
    deadline,
    end_request,
    get_request_id,
    get_timings,
    log_fields,
    record_chat,
    record_chat_failure,
    record_http_request,
    render_metrics,
    setup_logging,
    start_request,
)
from .security import identify_client

logger = logging.getLogger("rag_assistant.api")

# Docker checks /health every 30 s and Prometheus scrapes /metrics every 15 s:
# log them only at DEBUG to keep the logs readable.
QUIET_PATHS = {"/health", "/metrics"}

# Not counted in the HTTP metrics: scrapes would drown out real traffic.
UNMEASURED_PATHS = {"/metrics"}

# Sent with a 503 when every chat slot is taken. Chats take seconds to
# minutes, so a short wait is enough for a slot to free up.
BUSY_RETRY_AFTER_SECONDS = 5

# Sent with a 503 when the job queue (Redis) is unreachable.
QUEUE_RETRY_AFTER_SECONDS = 10

# Sent with a 503 when MAX_QUEUED_JOBS jobs are already waiting. Jobs take
# seconds to minutes, so ask the client to come back a little later.
QUEUE_FULL_RETRY_AFTER_SECONDS = 30

# On shutdown in thread mode, how long the API waits for the job the ingest
# worker is running. A deploy sends SIGTERM and Docker kills the container
# after stop_grace_period (2m in deploy/compose.prod.yml): wait almost that
# long, leaving ~10 s for the rest of the shutdown.
WORKER_STOP_WAIT_SECONDS = 110

# Job IDs are uuid4().hex. Anything else cannot be a job: 404 without a lookup.
JOB_ID = re.compile(r"[0-9a-f]{32}")

# How FastAPI runs endpoints, and why it matters here:
# - `async def` runs on the event loop: no thread needed, but it must never
#   block (no slow I/O, no model calls).
# - `def` runs in a shared pool of 40 threads. Chat must be `def`: the agent
#   makes blocking LLM calls. A long chat holds its thread the whole time.
# So /health and /metrics are `async def` and do no blocking work: they keep
# answering even when every thread is busy with chats.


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
    application = await asyncio.to_thread(get_application)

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


app = FastAPI(
    title="Local Agentic RAG API",
    description=(
        "Local document search and grounded chat "
        "powered by Ollama."
    ),
    version="0.1.0",
    lifespan=lifespan,
)


@lru_cache(maxsize=1)
def get_application() -> Application:

    return Application()


def _elapsed_ms(started: float) -> float:

    return round((time.perf_counter() - started) * 1000, 1)


@cache
def _known_routes() -> frozenset[str]:
    # getattr, not hasattr: the type checker can't narrow BaseRoute on hasattr.
    return frozenset(
        path
        for route in app.routes
        if isinstance(path := getattr(route, "path", None), str)
    )


def _record_metrics(request: Request, status: int, started: float) -> None:

    # The matched route's template ("/api/jobs/{job_id}"), not the raw URL:
    # one label for every job ID, so the metric's series stay bounded.
    path = getattr(request.scope.get("route"), "path", None) or request.url.path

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


api_key_header = APIKeyHeader(
    name="X-API-Key",
    auto_error=False,
    description="API key from the API_KEYS setting",
)


def authenticate(
    api_key: str | None = Security(api_key_header),
) -> str:
    """Who is calling? Returns the client name; 401 for a missing or wrong key."""

    application = get_application()

    if not application.api_keys:
        # Authentication is off (API_KEYS empty): local development only.
        return "anonymous"

    client = identify_client(application.api_keys, api_key)

    if client is None:
        raise HTTPException(
            status_code=401,
            detail="Missing or invalid API key",
            headers={"WWW-Authenticate": "ApiKey"},
        )

    return client


def require_client(
    client: str = Depends(authenticate),
) -> str:
    """
    Authenticate the caller, then apply the per-client rate limit.

    Returns the client name (used to scope chat sessions and jobs).
    Runs before the endpoint, like middleware for selected routes:
    /health, /ready and /metrics never reach it, so they are never limited.
    """

    application = get_application()

    # After auth: bad keys get a 401 and are never counted.
    limit = application.rate_limiter.check(client)

    if not limit.allowed:
        logger.info(
            "Rate limit exceeded",
            extra=log_fields(client=client, limit=limit.limit, retry_after=limit.retry_after),
        )

        raise HTTPException(
            status_code=429,
            detail=f"Rate limit exceeded: {limit.limit} requests per minute",
            headers={"Retry-After": str(limit.retry_after)},
        )

    return client


Client = Annotated[str, Depends(require_client)]

# Auth without the rate limit: for cheap reads a client repeats on purpose
# (polling a job), which must not use up the budget for chats and ingests.
Authenticated = Annotated[str, Depends(authenticate)]


async def require_chat_slot() -> AsyncIterator[None]:
    """
    Take one of the MAX_CONCURRENT_CHATS slots for this request, or refuse.

    Async on purpose: the check and the 503 need no thread, so a server
    whose threads are all busy can still say "busy" at once. The slot is
    given back after the endpoint finishes, whether it succeeded or failed.
    """

    slots = get_application().chat_slots

    if not slots.try_acquire():
        record_chat_failure("busy")

        logger.warning(
            "Chat refused: server busy",
            extra=log_fields(max_concurrent_chats=slots.limit),
        )

        raise HTTPException(
            status_code=503,
            detail=f"Server busy: {slots.limit} chats already running. Retry shortly.",
            headers={"Retry-After": str(BUSY_RETRY_AFTER_SECONDS)},
        )

    try:
        yield
    finally:
        slots.release()


# After Client in a signature: auth and the rate limit run first.
ChatSlot = Annotated[None, Depends(require_chat_slot)]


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
async def health() -> dict:
    """Liveness: answers from memory only, so it is never stuck behind chats."""

    application = get_application()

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


@app.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    body, content_type = render_metrics()

    return Response(content=body, media_type=content_type)


@app.post("/api/ingest", status_code=202)
def ingest(
    request: IngestRequest,
    client: Client,
    response: Response,
) -> dict:
    """
    Queue an ingest job and answer at once (202 Accepted).

    Indexing can take minutes, so it runs in the ingest worker, not in this
    request. Poll the Location header (GET /api/jobs/<id>) until the status
    is "done" or "failed".
    """

    application = get_application()

    root = application.settings.documents_path.resolve()

    target = (
        root / request.relative_path
    ).resolve()

    # Checked now, not in the worker: a bad request gets its error at once
    # and never takes a place in the queue.
    if target != root and root not in target.parents:

        raise HTTPException(
            status_code=400,
            detail="Path must be inside data/documents"
        )

    if not target.exists():

        logger.warning(
            "Ingest path not found",
            extra=log_fields(client=client),
        )

        raise HTTPException(
            status_code=404,
            detail="Document path was not found"
        )

    try:
        job = _queue_ingest_job(application, client, target.relative_to(root).as_posix())

    except RedisError as exc:
        # A queue fails CLOSED: never answer 202 for a job that was not stored.
        logger.error(
            "Ingest job not queued: Redis unreachable",
            extra=log_fields(client=client, error_type=type(exc).__name__),
        )

        raise HTTPException(
            status_code=503,
            detail="Job queue unavailable. Retry shortly.",
            headers={"Retry-After": str(QUEUE_RETRY_AFTER_SECONDS)},
        ) from exc

    response.headers["Location"] = f"/api/jobs/{job.id}"

    return job.public()


def _queue_ingest_job(application: Application, client: str, relative_path: str) -> Job:
    """The job that will handle this request: a waiting one, or a new one."""

    queue = application.job_queue

    # Deduplication ("coalescing"): the same client already has a job for this
    # path that has not started. It will read the files when it starts, so it
    # covers this request too. Checked BEFORE the size limit: joining a job
    # takes no new place in the queue.
    waiting = queue.find_queued(client, relative_path)

    if waiting is not None:
        logger.info(
            "Ingest request joined a waiting job",
            extra=log_fields(client=client, job_id=waiting.id, path=relative_path),
        )
        return waiting

    # Backpressure: a bounded queue. 503 (the system is full), not 429 (that
    # is the per-client rate limit). The check and the submit are two steps,
    # so a burst of requests can pass the limit by a few: a soft limit.
    limit = application.settings.max_queued_jobs

    if limit and queue.queued_count() >= limit:
        logger.warning(
            "Ingest job refused: queue full",
            extra=log_fields(client=client, limit=limit),
        )
        raise HTTPException(
            status_code=503,
            detail="Too many ingest jobs waiting. Retry later.",
            headers={"Retry-After": str(QUEUE_FULL_RETRY_AFTER_SECONDS)},
        )

    job = Job.new(client, relative_path)
    queue.submit(job)

    logger.info(
        "Ingest job queued",
        extra=log_fields(client=client, job_id=job.id, path=relative_path),
    )

    return job


@app.get("/api/jobs/{job_id}")
def get_job(
    job_id: str,
    client: Authenticated,
) -> dict:
    """The job's status: queued, running, done (with `result`) or failed (with `error`)."""

    try:
        job = (
            get_application().job_queue.get(job_id)
            if JOB_ID.fullmatch(job_id)
            else None
        )

    except RedisError as exc:
        raise HTTPException(
            status_code=503,
            detail="Job queue unavailable. Retry shortly.",
            headers={"Retry-After": str(QUEUE_RETRY_AFTER_SECONDS)},
        ) from exc

    # Another client's job answers exactly like a missing one, so job IDs
    # can't be used to learn what other clients are doing.
    if job is None or job.client != client:
        raise HTTPException(status_code=404, detail="Job not found")

    return job.public()


@app.post("/api/chat")
def chat(
    request: ChatRequest,
    client: Client,
    _slot: ChatSlot,
) -> dict:

    application = get_application()

    # Sessions are scoped to the client: another API key that guesses or
    # steals this session_id still cannot read this conversation.
    session_id = request.session_id or str(uuid.uuid4())

    timeout_seconds = application.settings.request_timeout_seconds

    # Another process may have ingested since: reload before answering.
    application.index_sync.ensure_fresh()

    try:

        with deadline(timeout_seconds):
            result = application.agent.run(
                request.message,
                f"{client}:{session_id}"
            )

    except TimeoutError as exc:
        reason = (
            "request_deadline"
            if isinstance(exc, DeadlineExceeded)
            else "llm_timeout"
        )

        record_chat_failure(reason)

        logger.warning(
            "Chat timed out",
            extra=log_fields(
                client=client,
                reason=reason,
                timeout_seconds=timeout_seconds,
                question_chars=len(request.message),
                timings_ms=get_timings(),
            ),
        )

        raise HTTPException(
            status_code=504,
            detail=f"Request timed out: {reason} (request_id={get_request_id()})"
        ) from exc

    except ValueError as exc:

        record_chat_failure("rejected")

        logger.warning(
            "Chat rejected",
            extra=log_fields(
                client=client,
                error_type=type(exc).__name__,
                question_chars=len(request.message),
            ),
        )

        raise HTTPException(
            status_code=400,
            detail=str(exc)
        ) from exc

    except Exception as exc:

        record_chat_failure("error")

        logger.error(
            "Chat failed",
            exc_info=True,
            extra=log_fields(
                client=client,
                error_type=type(exc).__name__,
                question_chars=len(request.message),
                timings_ms=get_timings(),
            ),
        )

        # The details are in the log; the caller gets the request ID to find them.
        raise HTTPException(
            status_code=502,
            detail=f"Local RAG request failed (request_id={get_request_id()})"
        ) from exc

    actions = [item.action for item in result.activities]
    cache_hit = "answer_cache_hit" in actions

    record_chat(cache_hit)

    # Lengths and counts only: never the question or answer text.
    logger.info(
        "Chat completed",
        extra=log_fields(
            client=client,
            session_id=session_id,
            question_chars=len(request.message),
            answer_chars=len(result.answer),
            searches=actions.count("search_documents"),
            sources=len(result.sources),
            cache_hit=cache_hit,
            # hit | chat_hit | miss | chat_miss | off | not_checked
            cache_status=result.cache_status,
            small_talk="small_talk" in actions,
            timings_ms=get_timings(),
        ),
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

    # Not ready while the models are still loading. "failed" does not block:
    # the checks above (or the logs) show what is wrong.
    checks["warmup"] = getattr(application, "warmup_status", "off")

    ok = (
        checks["vector_store"] == "ok"
        and checks["llm"] == "ok"
        and checks.get("indexed_chunks", 0) > 0
        and checks["warmup"] not in ("pending", "running")
    )
    return JSONResponse(status_code=200 if ok else 503, content={"ready": ok, **checks})