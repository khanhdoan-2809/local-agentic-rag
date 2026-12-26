"""Accounts database against a REAL PostgreSQL: the users table.

DATABASE_TEST_URL is a superuser login. CI sets it, so there the tests FAIL without
a database. Locally they use `docker compose up -d postgres`, or skip.

Every run gets a database of its own and drops it afterwards.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterator

import pytest
from sqlalchemy import URL, Engine, create_engine, text
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError
from sqlalchemy.orm import Session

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
