from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")

def _path_from_env(name: str, default: str) -> Path:
    value = Path(os.getenv(name, default)).expanduser()
    return value if value.is_absolute() else (PROJECT_ROOT / value).resolve()

def _init_from_env(name: str, default: str, minimum: int = 1) -> int:
    raw = os.getenv(name)

    try:
        value = int(raw) if raw is not None else default
    except ValueError as exc:
        raise ValueError(
            f"{name} must be an integer; received {raw!r}"
        ) from exc

        if value < minimum:
            raise ValueError(f"{name} must be >= {minimum}")

        return value

