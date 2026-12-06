"""
Rule: log IDs, counts, lengths and timings. Never log question or answer
text, document text, API keys or request headers.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from typing import Any

from .context import get_request_id
from .. import config


def log_fields(**fields: Any) -> dict[str, dict[str, Any]]:
    return {"fields": fields}

class JsonFormatter(logging.Formatter):

    def format(self, record: logging.LogRecord) -> str:

        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }

        request_id = get_request_id()

        if request_id:
            payload["request_id"] = request_id

        fields = getattr(record, "fields", None)

        if isinstance(fields, dict):
            for key, value in fields.items():
                payload.setdefault(key, value)

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, ensure_ascii=False, default=str)

config
def setup_logging(level: str = "INFO") -> None:
    """Send every log line (ours and uvicorn's) to stdout as JSON."""

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())

    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)

    # uvicorn installs its own handlers; route its logs through ours instead.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True

    # Our middleware already writes one line per request.
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)

    # The OpenAI client logs every HTTP call to Ollama at INFO: too noisy.
    # (Newer versions use the "httpx2" package, older ones "httpx".)
    for name in ("httpx", "httpx2"):
        logging.getLogger(name).setLevel(logging.WARNING)