"""deploy/create-tables.sql is run by hand. It must build what the models describe."""

from __future__ import annotations

import pytest
from accounts_database import CREATE_TABLES, create_tables, read, run
from sqlalchemy import Engine

from rag_shared.db import Base

pytestmark = pytest.mark.integration

COLUMNS = """
    SELECT table_name, column_name, data_type, is_nullable, column_default
    FROM information_schema.columns WHERE table_schema = 'public'
    ORDER BY table_name, column_name
"""
CONSTRAINTS = """
    SELECT conrelid::regclass::text AS table_name, conname,
           pg_get_constraintdef(oid) AS definition
    FROM pg_constraint WHERE connamespace = 'public'::regnamespace AND contype <> 'n'
    ORDER BY 1, 2
"""
INDEXES = """
    SELECT tablename, indexname, indexdef FROM pg_indexes
    WHERE schemaname = 'public' ORDER BY tablename, indexname
"""

# As they were before the audit log.
OLD_SESSIONS = """
    DROP TABLE usage_events, audit_logs, password_reset_tokens;
    ALTER TABLE auth_sessions DROP COLUMN last_used_at, DROP COLUMN revoke_reason,
        DROP COLUMN ip, DROP COLUMN user_agent;
"""


def structure(engine: Engine) -> list[list[dict]]:
    return [read(engine, query) for query in (COLUMNS, CONSTRAINTS, INDEXES)]


def rights(engine: Engine) -> list[dict]:
    return read(
        engine,
        """
        SELECT grantee, table_name, NULL AS column_name, privilege_type
        FROM information_schema.table_privileges WHERE grantee IN ('rag_chat', 'rag_admin')
        UNION ALL
        SELECT grantee, table_name, column_name, privilege_type
        FROM information_schema.column_privileges WHERE grantee IN ('rag_chat', 'rag_admin')
        ORDER BY 1, 2, 3, 4
        """,
    )


def test_it_builds_what_the_models_describe(login):
    engine = login("rag_owner")
    Base.metadata.create_all(engine)
    expected = structure(engine)
    Base.metadata.drop_all(engine)

    create_tables(engine)

    assert structure(engine) == expected


def test_running_it_again_changes_nothing(owner):
    before = structure(owner), rights(owner)

    create_tables(owner)

    assert (structure(owner), rights(owner)) == before


def test_it_upgrades_a_database_from_before_the_audit_log(owner):
    before = structure(owner), rights(owner)
    run(owner, "INSERT INTO users (id, email, password_hash) VALUES "
               "(gen_random_uuid(), 'an@example.com', 'x')")
    run(owner, OLD_SESSIONS)

    create_tables(owner)

    assert (structure(owner), rights(owner)) == before
    assert len(read(owner, "SELECT id FROM users")) == 1


def test_it_takes_back_a_right_given_by_hand(owner):
    before = rights(owner)
    run(owner, "GRANT UPDATE, DELETE ON users TO rag_chat")

    create_tables(owner)

    assert rights(owner) == before


def test_the_file_is_plain_ascii():
    # PowerShell 5 changes other characters on their way to psql.
    assert CREATE_TABLES.read_bytes().isascii()
