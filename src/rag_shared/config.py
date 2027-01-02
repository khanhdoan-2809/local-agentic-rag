"""Settings that both projects read the same way. Each project has its own config.py."""

from __future__ import annotations

import os
import re
from pathlib import Path

from dotenv import load_dotenv

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")


def log_level_from_env(default: str = "INFO") -> str:
    value = os.getenv("LOG_LEVEL", default).strip().upper()

    if value not in LOG_LEVELS:
        raise ValueError(
            f"LOG_LEVEL must be one of {', '.join(LOG_LEVELS)}; received {value!r}"
        )

    return value


def origin_from_env(name: str) -> str:
    """Exactly what a browser sends as `Origin`: no path, and no slash at the end."""

    value = os.getenv(name, "").strip().lower()

    if value and not re.fullmatch(r"https?://[^/?#\s]+", value):
        raise ValueError(
            f"{name} must be a scheme and a host, like https://chat.example.com; "
            f"received {value!r}"
        )

    return value


def int_from_env(name: str, default: int, minimum: int = 1) -> int:
    raw = os.getenv(name)

    try:
        value = int(raw) if raw is not None else default
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer; received {raw!r}") from exc

    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")

    return value
