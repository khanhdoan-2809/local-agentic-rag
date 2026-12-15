"""
Label rule: every label must have a small, fixed set of values. Each value
combination is its own time series (like a row per GROUP BY key), so a
request ID or a raw URL as a label would grow memory without limit.
"""

from __future__ import annotations

from collections.abc import Set

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

# Bounded label values.
KNOWN_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")
# Steps of one RAG request, in order: embed the question, search (dense = by
# meaning, bm25 = by keywords), rerank, build the LLM prompt, LLM answer.
STEPS = ("embed", "dense", "bm25", "rerank", "context", "llm")
# busy = refused at once because MAX_CONCURRENT_CHATS chats were already running.
CHAT_FAILURE_REASONS = ("rejected", "busy", "request_deadline", "llm_timeout", "error")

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


def _create_label_values() -> None:
    # pre-initialize all Prometheus label
    for cache_hit in ("true", "false"):
        CHATS.labels(cache_hit=cache_hit)

    for reason in CHAT_FAILURE_REASONS:
        CHAT_FAILURES.labels(reason=reason)

    for step in STEPS:
        STEP_LATENCY.labels(step=step)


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


def record_chat_failure(reason: str) -> None:
    CHAT_FAILURES.labels(
        reason=reason if reason in CHAT_FAILURE_REASONS else "error"
    ).inc()


def render_metrics() -> tuple[bytes, str]:
    return generate_latest(), CONTENT_TYPE_LATEST