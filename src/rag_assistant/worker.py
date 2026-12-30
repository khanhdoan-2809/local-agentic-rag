"""The ingest worker as its own process, for INGEST_WORKER=external:

    python -m rag_assistant.worker
"""

from __future__ import annotations

from rag_shared.observability import setup_logging

from .application import Application
from .config import Settings
from .jobs import run_worker_process


def main() -> None:
    settings = Settings.from_env()
    setup_logging(settings.log_level)
    run_worker_process(Application(settings).ingest_worker, settings.worker_metrics_port)


if __name__ == "__main__":
    main()
