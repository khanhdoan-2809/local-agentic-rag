from __future__ import annotations

import io
import urllib.request
from dataclasses import replace

import pytest
from fakes import ScriptedLLM, cite_first_evidence, search_call
from fastapi.testclient import TestClient

from rag_assistant import api
from rag_assistant.agent.prompts import EMPTY_INDEX_MESSAGE
from rag_assistant.api.main import _known_routes
from rag_shared.db import create_db_engine


@pytest.fixture
def client(monkeypatch, indexed_app):
    """API client whose endpoints use the fake-wired app instead of real models."""
    monkeypatch.setattr(api.dependencies, "get_application", lambda: indexed_app)
    return TestClient(api.app)


def test_health_says_nothing_about_the_server(client):
    response = client.get("/health")

    assert (response.status_code, response.json()) == (200, {"status": "ok"})


def test_status_is_for_people_who_are_logged_in(client, indexed_app):
    assert client.get("/api/v1/status").json() == {
        "indexed_chunks": indexed_app.store.count(),
        "chat_model": "test-model",
        "embedding_model": "fake-hash-embedder",
    }


@pytest.mark.parametrize(
    "path",
    [
        "/health",
        "/ready",
        "/api/v1/ingest",
        "/api/v1/jobs/{job_id}",
        "/api/v1/chat",
        # The old paths have their own labels: that shows who still uses them.
        "/api/ingest",
        "/api/jobs/{job_id}",
        "/api/chat",
    ],
)
def test_every_route_has_its_own_metrics_label(path):
    # Routes live in routers (api/routes/). A path missing from the allowlist
    # would have all its metrics lumped under route="other".
    assert path in _known_routes()


def test_metrics_include_the_ingest_queue(client):
    body = client.get("/metrics").text

    assert "rag_jobs_queued" in body
    assert "rag_jobs_oldest_wait_seconds" in body
    # Every outcome is there from the start, so rate() sees the first failure.
    assert 'rag_jobs_finished_total{outcome="gave_up"} ' in body


def test_ready_is_503_when_the_llm_is_unreachable(client):
    response = client.get("/ready")

    body = response.json()
    assert response.status_code == 503
    assert body["ready"] is False
    assert body["vector_store"] == "ok"
    # Not the address, or why: anyone can call this.
    assert body["llm"] == "unreachable"


@pytest.mark.parametrize(
    ("credentials", "status", "llm"),
    [(object(), 200, "ok"), (None, 503, "no AWS credentials")],
)
def test_ready_on_bedrock_checks_aws_credentials(
    monkeypatch, client, indexed_app, database_up, credentials, status, llm
):
    import boto3

    # A fake session: the test never looks for real credentials or calls AWS.
    class FakeSession:
        def get_credentials(self):
            return credentials

    monkeypatch.setattr(boto3, "Session", FakeSession)
    monkeypatch.setattr(
        indexed_app, "settings", replace(indexed_app.settings, llm_provider="bedrock")
    )

    response = client.get("/ready")

    assert response.status_code == status
    assert response.json()["llm"] == llm


def test_without_a_database_the_api_is_not_ready(client):
    response = client.get("/ready")

    assert response.status_code == 503
    assert response.json()["database"] == "off"


def test_ready_is_503_when_the_database_is_down(monkeypatch, client, indexed_app):
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda *args, **kwargs: io.BytesIO(b'{"data": [{"id": "test-model"}]}'),
    )
    # Nothing listens on port 9.
    indexed_app.db_engine = create_db_engine("postgresql://rag_chat:x@127.0.0.1:9/rag")
    response = client.get("/ready")

    assert response.status_code == 503
    assert response.json()["database"] == "unreachable"
    assert "rag_chat" not in response.text


def test_ingest_rejects_path_traversal(client):
    response = client.post("/api/v1/ingest", json={"relative_path": "../"})

    assert response.status_code == 400


def test_ingest_missing_path_is_404(client):
    response = client.post("/api/v1/ingest", json={"relative_path": "missing.md"})

    assert response.status_code == 404


def test_chat_returns_an_answer_with_sources(client, indexed_app):
    indexed_app.agent.llm = ScriptedLLM(
        [search_call("loan-to-value"), cite_first_evidence("80% [[{chunk_id}]]")]
    )

    response = client.post("/api/v1/chat", json={"message": "What is the max LTV?"})

    body = response.json()
    assert response.status_code == 200
    assert body["session_id"]
    assert body["sources"][0]["source"] == "loan_policy.md"


def test_chat_on_an_empty_index_says_so_without_the_llm(monkeypatch, app):
    app.agent.llm = ScriptedLLM([])  # the API would return 502 if the LLM were called
    monkeypatch.setattr(api.dependencies, "get_application", lambda: app)

    response = TestClient(api.app).post("/api/v1/chat", json={"message": "What is the max LTV?"})

    body = response.json()
    assert response.status_code == 200
    assert body["answer"] == EMPTY_INDEX_MESSAGE
    assert body["sources"] == []


def test_chat_rejects_an_empty_message(client):
    response = client.post("/api/v1/chat", json={"message": ""})

    assert response.status_code == 422


def test_chat_returns_502_when_the_llm_fails(client, indexed_app):
    indexed_app.agent.llm = ScriptedLLM([])  # raises on the first call

    response = client.post("/api/v1/chat", json={"message": "What is the max LTV?"})

    assert response.status_code == 502
