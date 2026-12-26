"""Database code that needs no PostgreSQL. The rest: test_database_integration.py."""

from __future__ import annotations

from rag_assistant.db import create_db_engine, database_is_up


def test_no_database_url_means_no_engine():
    assert create_db_engine("") is None


def test_a_dead_database_is_reported_without_its_password(caplog):
    # Nothing listens on port 9.
    engine = create_db_engine("postgresql://rag_chat:secret-password@127.0.0.1:9/rag")
    assert engine is not None

    assert database_is_up(engine) is False
    assert "secret-password" not in caplog.text
