"""The admin API without a database: how it starts, and what it refuses to start with.

Its login, cookie and Origin checks are in test_database_integration.py.
"""

from __future__ import annotations

import subprocess
import sys
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from rag_admin import api as admin_api
from rag_admin.api.dependencies import admin_tools
from rag_admin.config import Settings

SETTINGS = {
    "DATABASE_URL": "postgresql://rag_admin:x@127.0.0.1:9/rag",  # nothing listens there
    "JWT_SECRET": "a" * 32,
    "ADMIN_ORIGIN": "https://admin.example.com",
}


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    for name, value in SETTINGS.items():
        monkeypatch.setenv(name, value)

    admin_tools.cache_clear()
    yield
    admin_tools.cache_clear()


@pytest.mark.parametrize(
    ("missing", "error"),
    [
        ("DATABASE_URL", "needs DATABASE_URL"),
        ("ADMIN_ORIGIN", "and ADMIN_ORIGIN"),
        ("JWT_SECRET", "JWT_SECRET must have"),
    ],
)
def test_a_missing_setting_stops_the_start(monkeypatch, missing, error):
    monkeypatch.setenv(missing, "")

    with pytest.raises(ValueError, match=error), TestClient(admin_api.app):
        pass


@pytest.mark.parametrize(
    "origin",
    ["admin.example.com", "https://admin.example.com/", "https://admin.example.com/login", "*"],
)
def test_an_origin_no_browser_would_send_is_refused(monkeypatch, origin):
    # Otherwise the API starts, and then answers 403 to every login.
    monkeypatch.setenv("ADMIN_ORIGIN", origin)

    with pytest.raises(ValueError, match="ADMIN_ORIGIN must be"):
        Settings.from_env()


def test_it_uses_its_own_audience():
    tools = admin_tools()

    assert tools.access_tokens.audience == "admin"
    assert tools.origin == SETTINGS["ADMIN_ORIGIN"]
    assert tools.setup_lifetime == timedelta(hours=24)


def test_the_limits_can_be_set(monkeypatch):
    monkeypatch.setenv("SETUP_TOKEN_HOURS", "2")
    monkeypatch.setenv("LOGIN_RATE_LIMIT_PER_MINUTE", "1")

    tools = admin_tools()

    assert tools.setup_lifetime == timedelta(hours=2)
    assert [tools.login_limiter.check("a").allowed for _ in range(2)] == [True, False]


def test_health_does_not_need_the_database():
    with TestClient(admin_api.app) as client:
        assert (client.get("/health").status_code, client.get("/ready").status_code) == (200, 503)
        assert client.get("/ready").json() == {"ready": False, "database": "unreachable"}


def test_errors_look_like_those_of_the_chat_api():
    with TestClient(admin_api.app, headers={"Origin": SETTINGS["ADMIN_ORIGIN"]}) as client:
        unknown = client.get("/api/v1/chat")
        down = client.post(
            "/api/v1/auth/browser/login", json={"email": "an@example.com", "password": "x"}
        )

    assert (unknown.status_code, unknown.json()["code"]) == (404, "not_found")
    assert (down.status_code, down.json()["code"]) == (503, "database_unavailable")
    assert down.json()["request_id"] == down.headers["X-Request-ID"]


def test_every_route_has_its_own_metrics_label():
    known = admin_api.main._known_routes()

    assert {"/health", "/api/v1/auth/browser/login", "/api/v1/admin/users/{user_id}"} <= known


def test_it_loads_no_models_and_no_redis():
    code = (
        "import sys, rag_admin.api; "
        "print([name for name in ('torch', 'chromadb', 'redis') if name in sys.modules])"
    )

    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)

    assert result.stdout.strip() == "[]", result.stderr
