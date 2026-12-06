"""Observability for the API.

context.py  - request ID and step timings for the current request (ContextVars)
timing.py   - timed("step"): measure how long a block takes
logs.py     - one JSON object per log line, with the request ID added automatically
deadline.py - a time budget for the whole request (REQUEST_TIMEOUT_SECONDS)
(metrics will live here later, e.g. metrics.py)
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
from .timing import timed

__all__ = [
    "DeadlineExceeded",
    "JsonFormatter",
    "add_timing",
    "clean_request_id",
    "deadline",
    "end_request",
    "get_request_id",
    "get_timings",
    "log_fields",
    "remaining_seconds",
    "setup_logging",
    "start_request",
    "timed",
]