"""Latency per RAG step: embed, dense + bm25 (search), rerank, context, llm."""

from __future__ import annotations

import logging
import sys

from fakes import ScriptedLLM, cite_first_evidence
from fastapi.testclient import TestClient

from rag_assistant import api, cli
from rag_assistant.observability.metrics import STEPS

LTV = "What is the max LTV?"
# The fake LLM is not timed (the real client times its own calls), so "llm"
# is missing here; every other step must be measured.
RETRIEVAL_AND_CONTEXT = ["embed", "dense", "bm25", "rerank", "context"]


def test_steps_are_listed_in_request_order():
    assert STEPS == ("embed", "dense", "bm25", "rerank", "context", "llm")


def test_chat_log_has_time_per_step_in_order(monkeypatch, caplog, indexed_app):
    indexed_app.agent.llm = ScriptedLLM([cite_first_evidence("80% [[{chunk_id}]]")])
    monkeypatch.setattr(api.dependencies, "get_application", lambda: indexed_app)

    with caplog.at_level(logging.INFO, logger="rag_assistant.api"):
        body = TestClient(api.app).post("/api/v1/chat", json={"message": LTV}).json()

    [timings] = [
        record.fields["timings_ms"]
        for record in caplog.records
        if record.getMessage() == "Chat completed"
    ]
    assert list(timings) == RETRIEVAL_AND_CONTEXT
    assert all(ms >= 0 for ms in timings.values())
    # Timings are for logs, metrics and the CLI; chat users don't see them.
    assert "timings_ms" not in body


def _context_count(metrics_text: str) -> float:
    line = next(
        line
        for line in metrics_text.splitlines()
        if line.startswith('rag_step_duration_seconds_count{step="context"}')
    )
    return float(line.split()[-1])


def test_context_step_is_a_metric(monkeypatch, indexed_app):
    indexed_app.agent.llm = ScriptedLLM([cite_first_evidence("80% [[{chunk_id}]]")])
    monkeypatch.setattr(api.dependencies, "get_application", lambda: indexed_app)
    client = TestClient(api.app)

    before = _context_count(client.get("/metrics").text)
    client.post("/api/v1/chat", json={"message": LTV})
    after = _context_count(client.get("/metrics").text)

    # Counted as its own step, not under "other".
    assert after == before + 1


def test_cli_ask_prints_time_per_step(monkeypatch, capsys, indexed_app):
    indexed_app.agent.llm = ScriptedLLM([cite_first_evidence("80% [[{chunk_id}]]")])
    monkeypatch.setattr(cli, "Application", lambda: indexed_app)
    monkeypatch.setattr(sys, "argv", ["local-rag", "ask", LTV])

    cli.main()

    out = capsys.readouterr().out
    timings = out.split("Timings:")[1]
    for step in [*RETRIEVAL_AND_CONTEXT, "total"]:
        assert f"- {step}: " in timings
