"""Settings that both projects read the same way. Each project has its own config.py."""

from __future__ import annotations

import os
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
