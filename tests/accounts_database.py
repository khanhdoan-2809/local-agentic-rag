"""Fixtures for tests against a REAL PostgreSQL. conftest.py loads them for every file.

DATABASE_TEST_URL is a superuser login. If it is set, the tests FAIL without a
database. If not, they use `docker compose up -d postgres`, or skip.

Every test gets a database of its own and drops it afterwards. Its tables and rights
come from deploy/create-tables.sql, the file you run by hand.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import URL, Engine, create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from rag_admin import api as admin_api
from rag_admin.api.dependencies import AdminTools, admin_tools
from rag_assistant import api
from rag_shared.auth.passwords import hash_password
from rag_shared.auth.tokens import AccessTokens
from rag_shared.db import User, create_db_engine
from rag_shared.rate_limit import MemoryRateLimiter

LOCAL_DEFAULT_URL = "postgresql://postgres:dev-master@127.0.0.1:5432/postgres"
CREATE_TABLES = Path(__file__).parent.parent / "deploy" / "create-tables.sql"

PASSWORD = "a long password"
ORIGIN = "https://admin.example.com"
CHAT_ORIGIN = "https://chat.example.com"
BROWSER = "/api/v1/auth/browser"


@pytest.fixture(scope="session")
def server() -> Iterator[Engine]:
    url = os.getenv("DATABASE_TEST_URL")
    engine = create_engine(
        url or LOCAL_DEFAULT_URL,
        isolation_level="AUTOCOMMIT",
        connect_args={"connect_timeout": 2},
    )

    try:
        with engine.connect() as connection:
            roles = connection.scalar(
                text("SELECT count(*) FROM pg_roles WHERE rolname LIKE 'rag\\_%'")
            )
    except OperationalError as exc:
        if url:
            pytest.fail(f"DATABASE_TEST_URL is set but PostgreSQL is unreachable: {exc}")
        pytest.skip("No local PostgreSQL (start it with: docker compose up -d postgres)")

    assert roles == 3, "Run deploy/create-db-users.sql on this server first"
    yield engine
    engine.dispose()


@pytest.fixture
def database_url(server: Engine) -> Iterator[URL]:
    """An empty database, set up like deploy/create-db-users.sql does."""

    name = f"rag_test_{uuid.uuid4().hex}"

    with server.connect() as connection:
        connection.execute(text(f"CREATE DATABASE {name}"))

    url = server.url.set(database=name)
    setup = create_engine(url)

    with setup.begin() as connection:
        connection.execute(text("GRANT CREATE ON SCHEMA public TO rag_owner"))

    setup.dispose()
    yield url

    with server.connect() as connection:
        connection.execute(text(f"DROP DATABASE {name} WITH (FORCE)"))


@pytest.fixture
def login(database_url: URL) -> Iterator[Callable[[str], Engine]]:
    """login("rag_chat"): an engine with that user's rights."""

    engines: list[Engine] = []

    def as_user(user: str) -> Engine:
        url = database_url.update_query_dict({"options": f"-c role={user}"})
        engine = create_db_engine(url.render_as_string(hide_password=False))
        assert engine is not None
        engines.append(engine)
        return engine

    yield as_user

    for engine in engines:
        engine.dispose()


def create_tables(owner: Engine) -> None:
    """Run deploy/create-tables.sql, as you do by hand."""

    connection = owner.raw_connection()

    try:
        driver = connection.driver_connection
        assert driver is not None
        driver.autocommit = True  # the file has its own BEGIN and COMMIT
        driver.execute(CREATE_TABLES.read_text(encoding="ascii"))
        driver.autocommit = False
    finally:
        connection.close()


@pytest.fixture
def owner(login) -> Engine:
    """The rag_owner login, with all tables created."""

    engine = login("rag_owner")
    create_tables(engine)
    return engine


@pytest.fixture
def chat_db(owner, login) -> Engine:
    return login("rag_chat")


@pytest.fixture
def admin_db(owner, login) -> Engine:
    return login("rag_admin")


def run(engine: Engine, statement: str, **values: Any) -> None:
    with engine.begin() as connection:
        connection.execute(text(statement), values)


def read(engine: Engine, query: str, **values: Any) -> list[dict[str, Any]]:
    with engine.connect() as connection:
        return [dict(row) for row in connection.execute(text(query), values).mappings()]


def add_user(engine: Engine, **values: Any) -> uuid.UUID:
    with Session(engine) as session, session.begin():
        user = User(**{"email": "an@example.com", "password_hash": "x"} | values)
        session.add(user)
        session.flush()
        return user.id


@pytest.fixture
def admin_account(owner) -> uuid.UUID:
    return add_user(owner, role="admin", password_hash=hash_password(PASSWORD))


# --- The chat API ---


@pytest.fixture
def chat_client(monkeypatch, admin_account, chat_db, indexed_app) -> TestClient:
    """The API with real logins. an@example.com is an admin."""

    api.app.dependency_overrides.clear()
    indexed_app.db_engine = chat_db
    indexed_app.access_tokens = AccessTokens("s" * 32, audience="chat")
    monkeypatch.setattr(api.dependencies, "get_application", lambda: indexed_app)
    return TestClient(api.app)


@pytest.fixture
def chat_page(chat_client, indexed_app) -> TestClient:
    """The chat page in a browser: it keeps cookies and sends its Origin."""

    indexed_app.settings = replace(indexed_app.settings, chat_origin=CHAT_ORIGIN)
    return TestClient(api.app, base_url=CHAT_ORIGIN, headers={"Origin": CHAT_ORIGIN})


def try_login(client: TestClient, email: str = "an@example.com", password: str = PASSWORD):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


def new_login(client: TestClient, **credentials: str) -> dict[str, Any]:
    response = try_login(client, **credentials)
    assert response.status_code == 200, response.text
    return response.json()


def as_header(tokens: dict[str, Any]) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def bearer(client: TestClient, **credentials: str) -> dict[str, str]:
    return as_header(new_login(client, **credentials))


def refresh(client: TestClient, tokens: dict[str, Any]):
    return client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})


def chats(client: TestClient, headers: dict[str, str]) -> int:
    return client.get("/api/v1/conversations", headers=headers).status_code


# --- The admin API ---


@pytest.fixture
def portal(admin_account, admin_db) -> Iterator[TestClient]:
    """The portal in a browser: it keeps cookies and sends its Origin."""

    tools = AdminTools(
        db_engine=admin_db,
        access_tokens=AccessTokens("a" * 32, audience="admin"),
        origin=ORIGIN,
        login_limiter=MemoryRateLimiter(0),
    )
    admin_api.app.dependency_overrides[admin_tools] = lambda: tools
    yield TestClient(admin_api.app, base_url=ORIGIN, headers={"Origin": ORIGIN})
    admin_api.app.dependency_overrides.clear()


def portal_login(portal: TestClient, email: str = "an@example.com", password: str = PASSWORD):
    """Also for the chat page: both log in the same way."""

    return portal.post(f"{BROWSER}/login", json={"email": email, "password": password})


@pytest.fixture(params=["portal", "chat_page"])
def page(request) -> TestClient:
    return request.getfixturevalue(request.param)


def cookie_name(page: TestClient) -> str:
    return "chat_refresh_token" if str(page.base_url) == CHAT_ORIGIN else "refresh_token"


@pytest.fixture
def admin(portal) -> TestClient:
    """The portal after an@example.com has logged in."""

    portal.headers.update(as_header(portal_login(portal).json()))
    return portal
