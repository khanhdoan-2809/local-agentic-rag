"""
API versions: every endpoint is under /api/v1, except probes and /metrics.

A breaking change (a field removed, renamed or newly required) needs a new
prefix. Adding an optional field does not.
"""

from __future__ import annotations

V1_PREFIX = "/api/v1"


def version_prefix(path: str) -> str:
    """The version prefix of a request path; "" outside the API (/health, ...)."""

    return V1_PREFIX if path.startswith(V1_PREFIX + "/") else ""
