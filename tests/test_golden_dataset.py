"""The labels in data/evaluation/questions.json must match the real PDFs.

A quote that is misspelled, or that also appears elsewhere, silently turns
into a wrong score. This fails instead, e.g. after a document is updated.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest

from rag_assistant.evaluation import normalize_for_match
from rag_assistant.ingestion import DocumentLoader, normalize_documents

ROOT = Path(__file__).resolve().parents[1]
DOCUMENTS = ROOT / "data" / "documents"
QUESTIONS = json.loads(
    (ROOT / "data" / "evaluation" / "questions.json").read_text(encoding="utf-8")
)


@pytest.fixture(scope="module")
def pages() -> dict[str, dict[int, str]]:
    """source -> page number -> text."""

    loader = DocumentLoader()

    return {
        path.name: {
            page.page: normalize_for_match(page.text)
            for page in normalize_documents(loader.load(path, DOCUMENTS))
        }
        for path in DOCUMENTS.glob("*.pdf")
    }


def test_every_quote_is_on_its_page_and_nowhere_else(pages):
    wrong = []

    for item in QUESTIONS:
        for evidence in item["evidence"]:
            quote = normalize_for_match(evidence["quote"])
            found = [
                number
                for number, text in pages[evidence["source"]].items()
                for _ in range(text.count(quote))
            ]
            if found != [evidence["page"]]:
                wrong.append((item["id"], evidence["quote"], evidence["page"], found))

    assert wrong == []


def test_ids_are_unique_and_only_unanswerable_questions_have_no_evidence():
    assert max(Counter(item["id"] for item in QUESTIONS).values()) == 1

    for item in QUESTIONS:
        assert (item["type"] == "unanswerable") == (item["evidence"] == []), item["id"]
