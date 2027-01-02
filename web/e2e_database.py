"""A throwaway PostgreSQL database for the browser tests.

Needs PostgreSQL: `docker compose up -d postgres`, or DATABASE_TEST_URL.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, text

sys.path.insert(0, str(Path(__file__).parents[1] / "tests"))

from accounts_database import LOCAL_DEFAULT_URL, create_tables

from rag_shared.db import create_db_engine


@contextmanager
def throwaway_database(name: str) -> Iterator[Callable[[str], str]]:
    """Gives the database's URL for one of its users."""

    server = create_engine(
        os.getenv("DATABASE_TEST_URL") or LOCAL_DEFAULT_URL, isolation_level="AUTOCOMMIT"
    )
    address = server.url.set(database=name)

    def drop() -> None:
        with server.connect() as connection:
            connection.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))

    def url(user: str) -> str:
        return address.update_query_dict({"options": f"-c role={user}"}).render_as_string(
            hide_password=False
        )

    drop()  # a run that was killed left it

    with server.connect() as connection:
        connection.execute(text(f"CREATE DATABASE {name}"))

    try:
        with create_engine(address).begin() as connection:
            connection.execute(text("GRANT CREATE ON SCHEMA public TO rag_owner"))

        owner = create_db_engine(url("rag_owner"))
        assert owner is not None
        create_tables(owner)
        owner.dispose()
        yield url
    finally:
        drop()
