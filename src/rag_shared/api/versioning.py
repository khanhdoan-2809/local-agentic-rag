"""
API versions: /api/v1/... is the contract; /api/... is the old, unversioned one.

Both are served by the same endpoint functions. The old paths differ in three
ways: errors keep their old shape (api/errors.py), the Location of a job stays
on the old path, and every response says the path is deprecated.

A breaking change (a field removed, renamed or newly required) needs a new
prefix. Adding an optional field does not.
"""

from __future__ import annotations

from datetime import UTC, datetime

V1_PREFIX = "/api/v1"
LEGACY_PREFIX = "/api"

LEGACY_DEPRECATED_SINCE = datetime(2026, 12, 24, tzinfo=UTC)


def version_prefix(path: str) -> str:
    """The version prefix of a request path; "" outside the API (/health, ...)."""

    # Longest first: every v1 path starts with /api/ too.
    for prefix in (V1_PREFIX, LEGACY_PREFIX):
        if path.startswith(prefix + "/"):
            return prefix

    return ""


def is_legacy(path: str) -> bool:
    return version_prefix(path) == LEGACY_PREFIX


def deprecation_headers(path: str) -> dict[str, str]:
    """
    Tell a client on an old path to move, and where to.

    Deprecation is RFC 9745: "@" + Unix time. Once a removal date is decided,
    add a Sunset header (RFC 8594) here.
    """

    successor = V1_PREFIX + path.removeprefix(LEGACY_PREFIX)

    return {
        "Deprecation": f"@{int(LEGACY_DEPRECATED_SINCE.timestamp())}",
        "Link": f'<{successor}>; rel="successor-version"',
    }
