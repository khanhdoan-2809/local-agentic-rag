"""The real API, with fake models and an LLM that only sleeps.

For load tests and capacity experiments without Ollama, a GPU or AWS:
everything except the models is the real code (FastAPI app, middleware,
auth, limits, Chroma, BM25, the agent loop).

    python tools/stub_server.py --port 8765 --llm-seconds 2 --max-chats 8
    python tools/load_test.py --url http://127.0.0.1:8765 --chats 60

Try --max-chats 0 (no limit) with --chats 60: more chats than the 40 server
threads, and watch /ready (a sync endpoint) get stuck while /health doesn't.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))  # fakes.py: fake models + the same wiring as tests

import uvicorn  # noqa: E402
from fakes import build_app, cite_first_evidence, make_settings  # noqa: E402

from rag_assistant import api  # noqa: E402
from rag_assistant.auth.permissions import Principal, Role  # noqa: E402

DOCUMENT = """# Loan Policy

## Loan-to-value
The maximum loan-to-value ratio is 80 percent of the appraised property value.
"""


class SleepyLLM:
    """Answers every question correctly, after `seconds` of doing nothing:
    a stand-in for a slow model that holds its server thread the whole time."""

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds
        self._reply = cite_first_evidence("Max LTV is 80% [[{chunk_id}]].")

    def complete(self, messages: list[dict], tools: list[dict] | None = None) -> Any:
        time.sleep(self.seconds)
        return SimpleNamespace(choices=[SimpleNamespace(message=self._reply(messages))])


class FakeOllama(BaseHTTPRequestHandler):
    """Answers GET /v1/models like Ollama, so /ready's model check passes fast.

    Without it /ready probes a closed port. On Windows a connect to a closed
    local port takes ~2 s to fail, which would hide what load does to /ready.
    """

    def do_GET(self) -> None:
        body = json.dumps({"data": [{"id": "test-model"}]}).encode()
        self.send_response(200 if self.path == "/v1/models" else 404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        pass  # quiet


def start_fake_ollama() -> str:
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)  # port 0: any free port
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}/v1"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--llm-seconds", type=float, default=2.0)
    parser.add_argument("--max-chats", type=int, default=8, help="MAX_CONCURRENT_CHATS; 0 = none")
    args = parser.parse_args()

    workdir = Path(tempfile.mkdtemp(prefix="rag-stub-"))
    settings = make_settings(
        workdir,
        warmup_on_startup=False,
        max_concurrent_chats=args.max_chats,
        ollama_base_url=start_fake_ollama(),
        ollama_model="test-model",
    )
    app = build_app(settings, llm=SleepyLLM(args.llm_seconds))
    (settings.documents_path / "loan_policy.md").write_text(DOCUMENT, encoding="utf-8")
    app.ingestion.ingest()

    # The test seam: every route reads the Application through this module.
    api.dependencies.get_application = lambda: app
    # No accounts here: every caller is the same admin.
    admin = Principal(uuid.uuid4(), uuid.uuid4(), Role.ADMIN)
    api.app.dependency_overrides[api.dependencies.current_principal] = lambda: admin
    print(
        f"Stub API on http://127.0.0.1:{args.port}: LLM sleeps {args.llm_seconds} s, "
        f"max {args.max_chats or 'unlimited'} chats at once. Data in {workdir}"
    )
    uvicorn.run(api.app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
