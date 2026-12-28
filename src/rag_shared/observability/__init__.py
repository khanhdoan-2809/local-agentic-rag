"""Observability for the API.

context.py  - request ID and step timings for the current request (ContextVars)
timing.py   - timed("step"): measure a block for both logs and metrics
logs.py     - one JSON object per log line, with the request ID added automatically
deadline.py - a time budget for the whole request (REQUEST_TIMEOUT_SECONDS)
metrics.py  - Prometheus counters and histograms, served at GET /metrics
"""

from .context import (
    add_timing,
    clean_request_id,
    end_request,
    get_request_id,
    get_timings,
    start_request,
)
from .deadline import DeadlineExceeded, deadline, remaining_seconds
from .logs import JsonFormatter, log_fields, setup_logging
from .metrics import (
    bounded_method,
    bounded_route,
    mark_queue_unreadable,
    record_chat,
    record_chat_failure,
    record_http_request,
    record_job_claimed,
    record_job_dropped,
    record_job_finished,
    record_login_check,
    record_queue_stats,
    record_step,
    render_metrics,
    start_metrics_server,
)
from .timing import timed

__all__ = [
    "DeadlineExceeded",
    "JsonFormatter",
    "add_timing",
    "bounded_method",
    "bounded_route",
    "clean_request_id",
    "deadline",
    "end_request",
    "get_request_id",
    "get_timings",
    "log_fields",
    "mark_queue_unreadable",
    "record_chat",
    "record_chat_failure",
    "record_http_request",
    "record_job_claimed",
    "record_job_dropped",
    "record_job_finished",
    "record_login_check",
    "record_queue_stats",
    "record_step",
    "remaining_seconds",
    "render_metrics",
    "setup_logging",
    "start_metrics_server",
    "start_request",
    "timed",
]