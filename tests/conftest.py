from __future__ import annotations

import os

import pytest
from fakes import build_app, make_settings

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
