"""Module 8: the API contract.

What clients may rely on: versioned paths (/api/v1), one error format with a
stable `code`, and an OpenAPI file that matches the code. The old /api/...
paths must keep answering exactly as before.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fakes import ScriptedLLM, cite_first_evidence, make_limiter, search_call
from fastapi.testclient import TestClient
from redis.exceptions import RedisError

from rag_admin import api as admin_api
from rag_assistant import api
from rag_assistant.agent import InvalidQuestion
from rag_assistant.security import ConcurrencyLimit
from rag_shared.auth.tokens import AccessTokens
from rag_shared.db import create_db_engine

DOCS = Path(__file__).parent.parent / "docs"
CONTRACTS = {"openapi.json": api.app, "openapi-admin.json": admin_api.app}


@pytest.fixture
def client(monkeypatch, indexed_app):
    monkeypatch.setattr(api.dependencies, "get_application", lambda: indexed_app)
    return TestClient(api.app)


def assert_problem(response, status: int, code: str) -> dict:
    """The one error format of /api/v1 (RFC 9457 + `code` and `request_id`)."""

    body = response.json()

    assert response.status_code == status, body
    assert response.headers["content-type"] == "application/problem+json"
    assert body["type"] == "about:blank"
    assert body["title"]
    assert body["status"] == status
    assert body["code"] == code
    assert isinstance(body["detail"], str)
    assert body["request_id"] == response.headers["X-Request-ID"]
    return body


# --- Errors: every failure has a code a program can branch on ---


@pytest.fixture
def real_login(indexed_app):
    """The real check instead of a test user. No token gets as far as the database."""

    api.app.dependency_overrides.clear()
    indexed_app.db_engine = create_db_engine("postgresql://rag_chat:x@127.0.0.1:9/rag")
    indexed_app.access_tokens = AccessTokens("s" * 32, audience="chat")


PUBLIC = {
    "/health",
    "/ready",
    "/metrics",
    "/api/v1/auth/login",
    "/api/v1/auth/password-reset",
    "/api/v1/auth/refresh",
}


def test_every_route_needs_a_login(client, real_login):
    closed = 0

    for path in api.main._known_routes() - PUBLIC:
        if path.startswith(("/docs", "/redoc", "/openapi")):
            continue

        for method in ("GET", "POST"):
            response = client.request(method, path.replace("{job_id}", "0" * 32), json={})

            if response.status_code != 405:
                assert response.status_code == 401, f"{method} {path}"
                assert response.headers["WWW-Authenticate"] == "Bearer"
                closed += 1

    # chat, conversations, ingest, jobs on both prefixes; logout, logout-all, status,
    # users/me, its password and the two failed-jobs routes on v1 only
    assert closed == 15


def test_missing_or_forged_token(client, real_login):
    for headers in ({}, {"Authorization": "Bearer forged"}, {"X-API-Key": "test-key-alice-000000"}):
        response = client.post("/api/v1/chat", json={"message": "hi"}, headers=headers)
        assert_problem(response, 401, "invalid_token")


def test_only_admins_ingest(client, indexed_app):
    headers = {"Authorization": "Bearer reader"}

    response = client.post("/api/v1/ingest", json={}, headers=headers)

    assert_problem(response, 403, "permission_denied")
    assert client.post("/api/ingest", json={}, headers=headers).status_code == 403
    assert indexed_app.job_queue.queued_count() == 0
    assert indexed_app.ingest_audit.rows == []


def test_only_admins_see_and_retry_failed_jobs(client):
    headers = {"Authorization": "Bearer reader"}

    for response in (
        client.get("/api/v1/failed-jobs", headers=headers),
        client.post(f"/api/v1/failed-jobs/{'0' * 32}/retry", headers=headers),
    ):
        assert_problem(response, 403, "permission_denied")


def test_without_a_database_nobody_gets_in(client):
    api.app.dependency_overrides.clear()

    response = client.post("/api/v1/chat", json={"message": "hi"})

    assert_problem(response, 503, "database_unavailable")


def test_rate_limited(client, indexed_app):
    indexed_app.rate_limiter = make_limiter(1)
    client.post("/api/v1/ingest", json={})

    response = client.post("/api/v1/ingest", json={})

    assert_problem(response, 429, "rate_limited")
    assert int(response.headers["Retry-After"]) > 0


# Three different 503s: same status, different codes.


def test_server_busy(client, indexed_app):
    indexed_app.chat_slots = ConcurrencyLimit(1)
    indexed_app.chat_slots.try_acquire()

    response = client.post("/api/v1/chat", json={"message": "hi"})

    assert_problem(response, 503, "server_busy")
    assert response.headers["Retry-After"] == "5"


def test_queue_full(client, monkeypatch, indexed_app):
    monkeypatch.setattr(indexed_app.job_queue, "queued_count", lambda: 10_000)

    response = client.post("/api/v1/ingest", json={})

    assert_problem(response, 503, "queue_full")


def test_queue_unavailable(client, monkeypatch, indexed_app):
    def down(*args):
        raise RedisError("secret-host:6379 refused")

    monkeypatch.setattr(indexed_app.job_queue, "find_queued", down)
    monkeypatch.setattr(indexed_app.job_queue, "get", down)
    monkeypatch.setattr(indexed_app.job_queue, "dead_letters", down)
    monkeypatch.setattr(indexed_app.job_queue, "find_dead_letter", down)

    for response in (
        client.post("/api/v1/ingest", json={}),
        client.get(f"/api/v1/jobs/{'0' * 32}"),
        client.get("/api/v1/failed-jobs"),
        client.post(f"/api/v1/failed-jobs/{'0' * 32}/retry"),
    ):
        body = assert_problem(response, 503, "queue_unavailable")
        assert "secret-host" not in json.dumps(body)


@pytest.mark.parametrize(
    ("path", "status", "code"),
    [("../", 400, "path_not_allowed"), ("missing.md", 404, "document_not_found")],
)
def test_bad_ingest_paths(client, path, status, code):
    response = client.post("/api/v1/ingest", json={"relative_path": path})

    assert_problem(response, status, code)


def test_unknown_job(client):
    assert_problem(client.get("/api/v1/jobs/nope"), 404, "job_not_found")


def test_validation_error_names_the_field_and_does_not_echo_the_input(client):
    response = client.post("/api/v1/chat", json={"message": "", "session_id": "s" * 101})

    body = assert_problem(response, 422, "validation_failed")
    assert {error["field"] for error in body["errors"]} == {"body.message", "body.session_id"}
    assert all(error["message"] for error in body["errors"])
    assert "s" * 101 not in response.text


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (TimeoutError("slow"), 504, "chat_timeout"),
        (InvalidQuestion("Question cannot be empty"), 400, "chat_rejected"),
        # A bug in a library, not in the question: its text stays inside.
        (ValueError("secret detail"), 502, "chat_failed"),
        (RuntimeError("secret detail"), 502, "chat_failed"),
    ],
)
def test_chat_failures(client, monkeypatch, indexed_app, error, status, code):
    def fail(*args):
        raise error

    monkeypatch.setattr(indexed_app.agent, "run", fail)

    response = client.post("/api/v1/chat", json={"message": "hi"})

    assert_problem(response, status, code)
    assert "secret detail" not in response.text


def test_errors_the_framework_raises_use_the_same_format(client):
    assert_problem(client.get("/api/v1/nope"), 404, "not_found")

    response = client.get("/api/v1/chat")
    assert_problem(response, 405, "method_not_allowed")
    assert response.headers["Allow"] == "POST"


def test_a_crash_is_a_problem_too(monkeypatch, indexed_app):
    def crash(*args):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(api.dependencies, "get_application", lambda: indexed_app)
    monkeypatch.setattr(indexed_app.job_queue, "get", crash)
    client = TestClient(api.app, raise_server_exceptions=False)

    response = client.get(f"/api/v1/jobs/{'0' * 32}", headers={"X-Request-ID": "trace-me"})

    body = assert_problem(response, 500, "internal_error")
    assert body["request_id"] == "trace-me"
    assert "secret detail" not in response.text


# --- Versions: v1 is current, the old paths still work unchanged ---


def test_v1_job_flow(client):
    submitted = client.post("/api/v1/ingest", json={})
    job = submitted.json()

    assert submitted.status_code == 202
    assert submitted.headers["Location"] == f"/api/v1/jobs/{job['id']}"
    assert client.get(submitted.headers["Location"]).json()["id"] == job["id"]
    assert "client" not in job
    assert "Deprecation" not in submitted.headers


def test_old_job_flow_stays_on_the_old_paths(client):
    submitted = client.post("/api/ingest", json={})
    job = submitted.json()

    assert submitted.status_code == 202
    assert submitted.headers["Location"] == f"/api/jobs/{job['id']}"

    polled = client.get(submitted.headers["Location"])
    assert polled.json() == job
    assert polled.headers["Link"] == f'</api/v1/jobs/{job["id"]}>; rel="successor-version"'


def test_old_and_new_chat_return_the_same_fields(client, indexed_app):
    bodies = []

    for path in ("/api/chat", "/api/v1/chat"):
        indexed_app.agent.llm = ScriptedLLM(
            [search_call("loan-to-value"), cite_first_evidence("80% [[{chunk_id}]]")]
        )
        bodies.append(client.post(path, json={"message": "Max LTV?", "session_id": path}).json())

    old, new = bodies
    assert set(old) == set(new) == {
        "answer", "session_id", "awaiting_reply", "activities", "sources",
    }  # fmt: skip
    assert set(old["sources"][0]) == {"chunk_id", "source", "page", "score"}
    assert set(old["activities"][0]) == {"action", "query", "result_count", "detail"}
    assert old["sources"] == new["sources"]


def test_old_errors_keep_the_old_shape(client):
    missing = client.post("/api/ingest", json={"relative_path": "missing.md"})
    assert missing.status_code == 404
    assert missing.headers["content-type"] == "application/json"
    assert missing.json() == {"detail": "Document path was not found"}

    invalid = client.post("/api/chat", json={"message": ""})
    assert invalid.status_code == 422
    assert invalid.json()["detail"][0]["loc"] == ["body", "message"]


def test_old_paths_announce_their_replacement_even_on_errors(client):
    response = client.post("/api/chat", json={"message": ""})

    # RFC 9745: "@" + the Unix time the path became deprecated (2026-12-24 UTC).
    assert response.headers["Deprecation"] == "@1798070400"
    assert response.headers["Link"] == '</api/v1/chat>; rel="successor-version"'


def test_a_path_that_never_existed_is_not_called_deprecated(client):
    assert "Deprecation" not in client.get("/api/nope").headers


# --- OpenAPI: the written contract matches the code ---


@pytest.mark.parametrize("name", CONTRACTS)
def test_openapi_file_is_up_to_date(name):
    written = json.loads((DOCS / name).read_text(encoding="utf-8"))

    assert written == CONTRACTS[name].openapi(), (
        "The API contract changed. Is the change safe for existing clients? "
        "If yes: python tools/export_openapi.py, then commit the files in docs/. "
        "If no (field removed, renamed, now required...): it belongs in /api/v2."
    )


def test_openapi_describes_v1_only():
    paths = api.app.openapi()["paths"]

    assert {path for path in paths if path.startswith("/api/")} == {
        "/api/v1/auth/login",
        "/api/v1/auth/logout",
        "/api/v1/auth/logout-all",
        "/api/v1/auth/password-reset",
        "/api/v1/auth/refresh",
        "/api/v1/chat",
        "/api/v1/conversations",
        "/api/v1/failed-jobs",
        "/api/v1/failed-jobs/{job_id}/retry",
        "/api/v1/ingest",
        "/api/v1/jobs/{job_id}",
        "/api/v1/status",
        "/api/v1/users/me",
        "/api/v1/users/me/password",
    }


def test_the_admin_api_has_only_its_own_routes():
    # And the test above: no admin route on the chat API.
    assert set(admin_api.app.openapi()["paths"]) == {
        "/health",
        "/ready",
        "/api/v1/admin/audit-logs",
        "/api/v1/admin/usage",
        "/api/v1/admin/users",
        "/api/v1/admin/users/{user_id}",
        "/api/v1/admin/users/{user_id}/password-reset",
        "/api/v1/admin/users/{user_id}/sessions",
        "/api/v1/admin/users/{user_id}/sessions/{session_id}",
        "/api/v1/auth/browser/login",
        "/api/v1/auth/browser/logout",
        "/api/v1/auth/browser/refresh",
        "/api/v1/auth/password-reset",
        "/api/v1/users/me",
        "/api/v1/users/me/password",
    }


@pytest.mark.parametrize("app", CONTRACTS.values(), ids=CONTRACTS.keys())
def test_openapi_documents_every_error_as_a_problem(app):
    spec = app.openapi()

    for path, operations in spec["paths"].items():
        if not path.startswith("/api/"):
            continue
        for operation in operations.values():
            errors = {s: r for s, r in operation["responses"].items() if s >= "400"}
            assert {"401", "422", "500", "503"} <= set(errors)
            for response in errors.values():
                assert response["content"] == {
                    "application/problem+json": {
                        "schema": {"$ref": "#/components/schemas/Problem"}
                    }
                }

    assert "HTTPValidationError" not in spec["components"]["schemas"]
