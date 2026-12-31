"""The real admin API on a throwaway database, for the browser tests.

Needs PostgreSQL: `docker compose up -d postgres`, or DATABASE_TEST_URL.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import uvicorn
from sqlalchemy import create_engine, text

sys.path.insert(0, str(Path(__file__).parents[2] / "tests"))

from accounts_database import LOCAL_DEFAULT_URL, PASSWORD, add_user, create_tables

from rag_shared.auth.passwords import hash_password
from rag_shared.db import create_db_engine

DATABASE = "rag_e2e"

server = create_engine(
    os.getenv("DATABASE_TEST_URL") or LOCAL_DEFAULT_URL, isolation_level="AUTOCOMMIT"
)


def drop() -> None:
    with server.connect() as connection:
        connection.execute(text(f"DROP DATABASE IF EXISTS {DATABASE} WITH (FORCE)"))


def url(user: str | None = None) -> str:
    address = server.url.set(database=DATABASE)

    if user:
        address = address.update_query_dict({"options": f"-c role={user}"})

    return address.render_as_string(hide_password=False)


drop()  # a run that was killed left it

with server.connect() as connection:
    connection.execute(text(f"CREATE DATABASE {DATABASE}"))

with create_engine(url()).begin() as connection:
    connection.execute(text("GRANT CREATE ON SCHEMA public TO rag_owner"))

owner = create_db_engine(url("rag_owner"))
assert owner is not None
create_tables(owner)
an = add_user(owner, full_name="An", role="admin", password_hash=hash_password(PASSWORD))

with owner.begin() as connection:
    for days, outcome in [(0, "ok"), (0, "error"), (3, "ok")]:
        connection.execute(
            text(
                "INSERT INTO usage_events (id, created_at, user_id, model, outcome, "
                "cache_hit, llm_calls, input_tokens, output_tokens) VALUES "
                "(gen_random_uuid(), now() - make_interval(days => :days), :an, 'm', "
                ":outcome, false, 2, 1500, 200)"
            ),
            {"days": days, "an": an, "outcome": outcome},
        )

owner.dispose()

os.environ |= {
    "DATABASE_URL": url("rag_admin"),
    "JWT_SECRET": "for-the-browser-tests-only-0123456789",
    "ADMIN_ORIGIN": "http://localhost:4173",
    "LOGIN_RATE_LIMIT_PER_MINUTE": "0",
}

try:
    uvicorn.run("rag_admin.api:app", port=8011, log_level="warning")
finally:
    drop()
