"""
Label rule: every label must have a small, fixed set of values. Each value
combination is its own time series (like a row per GROUP BY key), so a
request ID or a raw URL as a label would grow memory without limit.
"""

from __future__ import annotations

from collections.abc import Set

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
    start_http_server,
)

# Bounded label values.
KNOWN_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")
# Steps of one RAG request, in order: embed the question, search (dense = by
# meaning, bm25 = by keywords), rerank, build the LLM prompt, LLM answer.
STEPS = ("embed", "dense", "bm25", "rerank", "context", "llm")
# busy = refused at once because MAX_CONCURRENT_CHATS chats were already running.
CHAT_FAILURE_REASONS = ("rejected", "busy", "request_deadline", "llm_timeout", "error")
# How an ingest job ended. not_found: the file was deleted before the job ran.
# error: ingest raised. gave_up: a poison job that stopped the worker 3 times.
JOB_OUTCOMES = ("done", "not_found", "error", "gave_up")
# Ingest jobs take seconds to minutes: 1 s up to 1 h.
JOB_BUCKETS = (1, 5, 15, 30, 60, 120, 300, 600, 1800, 3600)

HTTP_REQUESTS = Counter(
    "rag_http_requests_total",
    "HTTP requests handled, by route and status code.",
    ["method", "route", "status"],
)

HTTP_LATENCY = Histogram(
    "rag_http_request_duration_seconds",
    "Time from request received to response sent.",
    ["method", "route"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 180, 300),
)

STEP_LATENCY = Histogram(
    "rag_step_duration_seconds",
    "Time spent in one pipeline step (one LLM call, one rerank, ...).",
    ["step"],
    buckets=(0.001, 0.005, 0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120),
)

CHATS = Counter(
    "rag_chats_total",
    "Successful chats, split by whether the answer cache was hit.",
    ["cache_hit"],
)

CHAT_FAILURES = Counter(
    "rag_chat_failures_total",
    "Chats that did not return an answer, by reason.",
    ["reason"],
)

LOGIN_CHECKS = Counter(
    "rag_login_checks_total",
    "Login checks while the login cache is on, split by whether it had the answer.",
    ["cache_hit"],
)

# ---------- Ingest jobs ----------
# Two sources, each for what it knows best:
# - EVENTS (a job finished, a retry) are counted by the worker when they happen.
# - STATE (how many waiting, how old) is read from Redis by a sampler thread,
#   so it stays visible when the worker is dead. See jobs/sampler.py.
# Never a job ID, client or path as a label: those go in the logs.

JOBS_FINISHED = Counter(
    "rag_jobs_finished_total",
    "Ingest jobs the worker finished, by outcome. Throughput and failure rate come from this.",
    ["outcome"],
)

JOB_DURATION = Histogram(
    "rag_job_duration_seconds",
    "Time the worker spent running one ingest job.",
    buckets=JOB_BUCKETS,
)

JOB_WAIT = Histogram(
    "rag_job_wait_seconds",
    "Time a job waited in the queue before its first run.",
    buckets=JOB_BUCKETS,
)

JOBS_RETRIED = Counter(
    "rag_jobs_retried_total",
    "Jobs run again after a worker stopped in the middle of them (crash, kill, deploy).",
)

JOBS_DROPPED = Counter(
    "rag_jobs_dropped_total",
    "Queued job IDs whose record was gone (expired or evicted). Should stay 0.",
)

JOBS_QUEUED = Gauge("rag_jobs_queued", "Ingest jobs waiting in the queue.")

JOBS_RUNNING = Gauge("rag_jobs_running", "Ingest jobs a worker is running (0 or 1).")

JOBS_DEAD_LETTER = Gauge(
    "rag_jobs_dead_letter",
    "Failed jobs a human should look at (local-rag jobs failed), kept 7 days.",
)

JOBS_OLDEST_WAIT = Gauge(
    "rag_jobs_oldest_wait_seconds",
    "Age of the oldest waiting job; 0 when the queue is empty.",
)

JOBS_CURRENT_RUN = Gauge(
    "rag_jobs_current_run_seconds",
    "How long the running job has been running; 0 when idle. Climbs when a job hangs.",
)

JOBS_WORKERS_ACTIVE = Gauge(
    "rag_jobs_workers_active",
    "1 while a worker's heartbeat is in the queue, else 0.",
)

JOBS_QUEUE_UP = Gauge(
    "rag_jobs_queue_up",
    "1 when the last read of the queue worked; 0 means the rag_jobs_* gauges are stale.",
)


def _create_label_values() -> None:
    # pre-initialize all Prometheus label
    for cache_hit in ("true", "false"):
        CHATS.labels(cache_hit=cache_hit)
        LOGIN_CHECKS.labels(cache_hit=cache_hit)

    for reason in CHAT_FAILURE_REASONS:
        CHAT_FAILURES.labels(reason=reason)

    for step in STEPS:
        STEP_LATENCY.labels(step=step)

    for outcome in JOB_OUTCOMES:
        JOBS_FINISHED.labels(outcome=outcome)


_create_label_values()


def bounded_route(path: str, known_routes: Set[str]) -> str:
    return path if path in known_routes else "other"


def bounded_method(method: str) -> str:
    return method if method in KNOWN_METHODS else "other"


def record_http_request(method: str, route: str, status: int, seconds: float) -> None:
    HTTP_REQUESTS.labels(method=method, route=route, status=str(status)).inc()
    HTTP_LATENCY.labels(method=method, route=route).observe(seconds)


def record_step(step: str, seconds: float) -> None:
    STEP_LATENCY.labels(step=step if step in STEPS else "other").observe(seconds)


def record_chat(cache_hit: bool) -> None:
    CHATS.labels(cache_hit="true" if cache_hit else "false").inc()


def record_login_check(cache_hit: bool) -> None:
    LOGIN_CHECKS.labels(cache_hit="true" if cache_hit else "false").inc()


def record_chat_failure(reason: str) -> None:
    CHAT_FAILURES.labels(
        reason=reason if reason in CHAT_FAILURE_REASONS else "error"
    ).inc()


def record_job_claimed(attempts: int, wait_seconds: float) -> None:
    """A worker took a job. Its first run records the wait; a later one is a retry.

    Only the first: a requeued job keeps its created_at, so its second wait
    would include the first run."""

    if attempts > 1:
        JOBS_RETRIED.inc()
    else:
        JOB_WAIT.observe(max(0.0, wait_seconds))


def record_job_finished(outcome: str, run_seconds: float | None) -> None:
    """run_seconds is None for a job that was not run (gave up)."""

    JOBS_FINISHED.labels(outcome=outcome if outcome in JOB_OUTCOMES else "error").inc()

    if run_seconds is not None:
        JOB_DURATION.observe(max(0.0, run_seconds))


def record_job_dropped() -> None:
    JOBS_DROPPED.inc()


def record_queue_stats(
    *,
    queued: int,
    running: int,
    dead_letter: int,
    oldest_wait_seconds: float,
    current_run_seconds: float,
    worker_alive: bool,
) -> None:
    """Set the queue gauges from one read of the queue. Plain values, so this
    module does not import the jobs package."""

    JOBS_QUEUED.set(queued)
    JOBS_RUNNING.set(running)
    JOBS_DEAD_LETTER.set(dead_letter)
    JOBS_OLDEST_WAIT.set(oldest_wait_seconds)
    JOBS_CURRENT_RUN.set(current_run_seconds)
    JOBS_WORKERS_ACTIVE.set(1 if worker_alive else 0)
    JOBS_QUEUE_UP.set(1)


def mark_queue_unreadable() -> None:
    """The queue could not be read: the other gauges keep their last values."""
    JOBS_QUEUE_UP.set(0)


def render_metrics() -> tuple[bytes, str]:
    return generate_latest(), CONTENT_TYPE_LATEST


def start_metrics_server(port: int) -> None:
    """Serve GET /metrics on this port from a background thread. For a process
    without the API (the external ingest worker)."""
    start_http_server(port)