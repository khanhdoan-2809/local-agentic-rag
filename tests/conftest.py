from __future__ import annotations

import os
import uuid

import pytest
from chromadb.api.shared_system_client import SharedSystemClient
from fakes import build_app, make_settings
from fastapi import Request

from rag_assistant import api
from rag_assistant.api.routes import health
from rag_shared.auth.permissions import Principal, Role

pytest_plugins = ["accounts_database"]

# Chroma is imported lazily inside ChromaStore, so this is set before Chroma loads.
os.environ.setdefault("ANONYMIZED_TELEMETRY", "False")

LOAN_DOC = """# Loan Policy

## Required documents
A standard loan application requires proof of identity, proof of income
and three months of bank statements.

## Loan-to-value
The maximum loan-to-value ratio is 80 percent of the appraised property value.
"""

API_DOC = """# API Standard

## Timeouts
Every downstream service call must set a timeout and retry at most twice with backoff.

## Logging
Never write passwords, tokens or full card numbers to application logs.
"""


def person(role: Role) -> Principal:
    return Principal(uuid.uuid4(), uuid.uuid4(), role)


PEOPLE = {
    "alice": person(Role.ADMIN),
    "bob": person(Role.ADMIN),
    "reader": person(Role.USER),
}


@pytest.fixture(autouse=True)
def logged_in():
    """API tests need no database: they call as alice, or as `Authorization: Bearer <name>`."""

    def caller(request: Request) -> Principal:
        return PEOPLE[request.headers.get("Authorization", "Bearer alice").removeprefix("Bearer ")]

    api.app.dependency_overrides[api.dependencies.current_principal] = caller
    yield
    api.app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def chroma_closed():
    """Chroma keeps every store open, and Windows allows only so many files."""

    before = set(SharedSystemClient._identifier_to_system)
    yield

    for path in set(SharedSystemClient._identifier_to_system) - before:
        SharedSystemClient._identifier_to_refcount.pop(path, None)
        SharedSystemClient._identifier_to_system.pop(path).stop()


@pytest.fixture
def settings(tmp_path):
    return make_settings(tmp_path)


@pytest.fixture
def documents(settings):
    """Two small Markdown files in a temp documents folder."""
    root = settings.documents_path
    root.mkdir(parents=True, exist_ok=True)
    (root / "loan_policy.md").write_text(LOAN_DOC, encoding="utf-8")
    (root / "api_standard.md").write_text(API_DOC, encoding="utf-8")
    return root


@pytest.fixture
def app(settings):
    """App wired with fakes and an empty index."""
    return build_app(settings)


@pytest.fixture
def indexed_app(app, documents):
    """App with the two sample files already ingested."""
    app.ingestion.ingest()
    return app


@pytest.fixture
def database_up(monkeypatch, app):
    """For /ready: a database that answers."""
    app.db_engine = object()
    monkeypatch.setattr(health, "database_is_up", lambda engine: True)
