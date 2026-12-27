"""Accounts database against a REAL PostgreSQL: the users table and real logins.

DATABASE_TEST_URL is a superuser login. CI sets it, so there the tests FAIL without
a database. Locally they use `docker compose up -d postgres`, or skip.

Every run gets a database of its own and drops it afterwards.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fakes import cite_first_evidence
from fastapi.testclient import TestClient
from redis import Redis
from sqlalchemy import URL, Engine, create_engine, text
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from rag_assistant import api
from rag_assistant.auth.passwords import hash_password
from rag_assistant.auth.tokens import AccessTokens
from rag_assistant.cache import RedisCache, TTLCache
from rag_assistant.db import Base, User, create_db_engine, database_is_up

pytestmark = pytest.mark.integration

LOCAL_DEFAULT_URL = "postgresql://postgres:dev-master@127.0.0.1:5432/postgres"


@pytest.fixture(scope="module")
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


@pytest.fixture
def owner(login) -> Engine:
    """The rag_owner login, with the users table created."""

    engine = login("rag_owner")
    Base.metadata.create_all(engine)
    return engine


def add_user(engine: Engine, **values: str) -> uuid.UUID:
    with Session(engine) as session, session.begin():
        user = User(**{"email": "an@example.com", "password_hash": "x"} | values)
        session.add(user)
        session.flush()
        return user.id


def test_a_new_user_is_an_active_normal_user(owner):
    user_id = add_user(owner)

    with Session(owner) as session:
        user = session.get_one(User, user_id)

    assert (user.role, user.is_active, user.failed_login_count) == ("user", True, 0)
    assert user.created_at.tzinfo is not None


def test_an_email_belongs_to_one_user(owner):
    add_user(owner)

    with pytest.raises(IntegrityError, match="uq_users_email"):
        add_user(owner)


def test_an_unknown_role_is_refused(owner):
    with pytest.raises(IntegrityError, match="ck_users_role"):
        add_user(owner, role="boss")


@pytest.mark.parametrize("user", ["rag_chat", "rag_admin"])
def test_a_new_table_is_closed_to_the_apis(owner, login, user):
    with (
        login(user).connect() as connection,
        pytest.raises(ProgrammingError, match="permission denied"),
    ):
        connection.execute(text("SELECT * FROM users"))


def test_database_is_up(owner):
    assert database_is_up(owner) is True


# --- Logging in over HTTP ---

PASSWORD = "a long password"

# What login and logout need: the same rights as you give rag_chat by hand.
CHAT_RIGHTS = (
    "GRANT SELECT, UPDATE (last_login_at, updated_at) ON users TO rag_chat",
    "GRANT SELECT, INSERT, UPDATE (revoked_at) ON auth_sessions TO rag_chat",
)


@pytest.fixture
def chat_db(owner, login) -> Engine:
    with owner.begin() as connection:
        for statement in CHAT_RIGHTS:
            connection.execute(text(statement))

    return login("rag_chat")


@pytest.fixture
def client(monkeypatch, owner, chat_db, indexed_app) -> TestClient:
    """The API with real logins. an@example.com is an admin."""

    api.app.dependency_overrides.clear()
    indexed_app.db_engine = chat_db
    indexed_app.access_tokens = AccessTokens("s" * 32, audience="chat")
    monkeypatch.setattr(api.dependencies, "get_application", lambda: indexed_app)
    add_user(owner, role="admin", password_hash=hash_password(PASSWORD))
    return TestClient(api.app)


def try_login(client: TestClient, email: str = "an@example.com", password: str = PASSWORD):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


def bearer(client: TestClient) -> dict[str, str]:
    response = try_login(client)
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def chats(client: TestClient, headers: dict[str, str]) -> int:
    return client.get("/api/v1/conversations", headers=headers).status_code


def run(engine: Engine, statement: str) -> None:
    with engine.begin() as connection:
        connection.execute(text(statement))


def test_a_login_works_until_logout(client):
    headers = bearer(client)
    assert chats(client, headers) == 200

    assert client.post("/api/v1/auth/logout", headers=headers).status_code == 204

    assert chats(client, headers) == 401
    assert chats(client, bearer(client)) == 200  # a new login is not affected


def test_the_token_response_is_never_cached(client):
    response = try_login(client, email=" An@Example.com ")

    assert response.headers["Cache-Control"] == "no-store"
    assert response.json()["expires_in"] == 900


def test_every_refused_login_looks_the_same(client, owner):
    add_user(owner, email="off@example.com", password_hash=hash_password(PASSWORD))
    run(owner, "UPDATE users SET is_active = false WHERE email = 'off@example.com'")

    refused = [
        try_login(client, password="wrong"),
        try_login(client, email="nobody@example.com"),
        try_login(client, email="off@example.com"),
    ]

    assert {response.status_code for response in refused} == {401}
    assert {(r.json()["code"], r.json()["detail"]) for r in refused} == {
        ("invalid_credentials", "Invalid email or password")
    }


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE users SET is_active = false",
        "UPDATE auth_sessions SET expires_at = now()",
        "UPDATE auth_sessions SET app = 'admin'",
        "DELETE FROM users",
    ],
)
def test_a_change_in_the_database_ends_the_login_at_once(client, owner, change):
    headers = bearer(client)
    assert chats(client, headers) == 200

    run(owner, change)

    assert chats(client, headers) == 401


def test_a_new_role_counts_from_the_next_request(client, owner):
    headers = bearer(client)
    assert client.post("/api/v1/ingest", json={}, headers=headers).status_code == 202

    run(owner, "UPDATE users SET role = 'user'")

    assert client.post("/api/v1/ingest", json={}, headers=headers).status_code == 403


# --- With AUTH_CACHE_TTL_SECONDS=30. The tests above run with it off. ---


@pytest.fixture
def clock(indexed_app) -> list[float]:
    """Turns the login cache on. clock[0] is the time in it."""

    now = [100.0]
    indexed_app.auth_cache = TTLCache(max_size=10, ttl_seconds=30, clock=lambda: now[0])
    return now


def test_logout_still_counts_at_once_with_the_cache(client, clock):
    headers = bearer(client)
    assert chats(client, headers) == 200

    assert client.post("/api/v1/auth/logout", headers=headers).status_code == 204

    assert chats(client, headers) == 401


def test_the_copy_is_deleted_after_the_logout_is_saved(client, owner, indexed_app):
    # The other way round, a request in between would save the old login again.
    ended = []

    class WatchingCache(TTLCache):
        def delete(self, key: str) -> None:
            with owner.connect() as connection:
                ended.append(connection.scalar(text("SELECT revoked_at FROM auth_sessions")))
            super().delete(key)

    indexed_app.auth_cache = WatchingCache(max_size=10, ttl_seconds=30)
    client.post("/api/v1/auth/logout", headers=bearer(client))

    assert len(ended) == 1 and ended[0] is not None


def test_a_change_in_the_database_waits_for_the_copy_to_expire(client, owner, clock):
    headers = bearer(client)
    assert chats(client, headers) == 200

    run(owner, "UPDATE users SET is_active = false")
    assert chats(client, headers) == 200  # the price of the cache

    clock[0] += 30
    assert chats(client, headers) == 401


def test_with_redis_down_postgresql_decides(client, owner, indexed_app):
    down = Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.2)
    indexed_app.auth_cache = RedisCache(down, "test", ttl_seconds=30)
    headers = bearer(client)
    assert chats(client, headers) == 200

    run(owner, "UPDATE users SET is_active = false")

    assert chats(client, headers) == 401


def test_more_logins_at_once_than_database_connections(client):
    # Holding a connection while hashing the password would run the pool (10) dry.
    with ThreadPoolExecutor(20) as threads:
        responses = list(threads.map(lambda _: try_login(client), range(20)))

    assert [response.status_code for response in responses] == [200] * 20


def test_no_database_connection_is_held_during_the_llm_call(client, chat_db, indexed_app):
    held = []
    reply = cite_first_evidence("Max LTV is 80% [[{chunk_id}]].")

    class WatchingLLM:
        def complete(self, messages, tools=None):
            held.append(chat_db.pool.checkedout())
            return SimpleNamespace(choices=[SimpleNamespace(message=reply(messages))])

    indexed_app.agent.llm = WatchingLLM()
    body = {"message": "What is the max LTV?"}

    assert client.post("/api/v1/chat", json=body, headers=bearer(client)).status_code == 200
    assert held and set(held) == {0}


def test_a_dead_database_is_503_not_401(client, indexed_app):
    # A 401 would make every client throw away a good login.
    headers = bearer(client)
    indexed_app.db_engine = create_db_engine("postgresql://rag_chat:x@127.0.0.1:9/rag")

    for response in (try_login(client), client.get("/api/v1/conversations", headers=headers)):
        assert response.status_code == 503
        assert response.json()["code"] == "database_unavailable"
        assert int(response.headers["Retry-After"]) > 0


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE users SET role = 'admin'",
        "UPDATE users SET password_hash = 'x'",
        "INSERT INTO users (id, email, password_hash) VALUES (gen_random_uuid(), 'b', 'x')",
        "DELETE FROM users",
    ],
)
def test_the_chat_login_cannot_make_an_admin(chat_db, statement):
    with pytest.raises(ProgrammingError, match="permission denied"):
        run(chat_db, statement)
