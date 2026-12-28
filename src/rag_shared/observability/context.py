"""
Per-request state, without passing it through every function.
"""

from __future__ import annotations

import re
import uuid
from contextvars import ContextVar, Token

REQUEST_ID_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")

_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)

_timings: ContextVar[dict[str, float] | None] = ContextVar("timings_ms", default=None)

RequestTokens = tuple[Token, Token]

def clean_request_id(raw: str | None) -> str:
    if raw and REQUEST_ID_RE.fullmatch(raw):
        return raw

    return uuid.uuid4().hex


def start_request(request_id: str) -> RequestTokens:
    return _request_id.set(request_id), _timings.set({})


def end_request(tokens: RequestTokens) -> None:
    request_token, timings_token = tokens
    _timings.reset(timings_token)
    _request_id.reset(request_token)


def get_request_id() -> str | None:
    return _request_id.get()


def add_timing(step: str, elapsed_ms: float) -> None:
    """Add time to a step. Repeated steps add up (e.g. 3 LLM calls)."""

    timings = _timings.get()

    if timings is None:
        # Not inside an API request (CLI, eval, tests): nothing to record.
        return

    timings[step] = timings.get(step, 0.0) + elapsed_ms


def get_timings() -> dict[str, float]:
    return {
        step: round(elapsed_ms, 1)
        for step, elapsed_ms in (_timings.get() or {}).items()
    }