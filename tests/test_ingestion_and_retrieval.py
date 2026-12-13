from __future__ import annotations

import pytest


def _indexed_sources(app) -> set[str]:
    return {record["metadata"]["source"] for record in app.store.get_all()}


# ---------- Ingestion ----------


def test_ingest_indexes_supported_files_and_ignores_others(app, documents):
    (documents / "notes.csv").write_text("a,b", encoding="utf-8")

    summary = app.ingestion.ingest()

    assert summary["files"] == 2
    assert summary["skipped"] == 0
    assert summary["chunks"] == app.store.count()
    assert app.store.count() > 0


def test_reingest_does_not_duplicate_chunks(indexed_app):
    before = indexed_app.store.count()

    indexed_app.ingestion.ingest()

    assert indexed_app.store.count() == before


def _count_embedded_texts(app) -> list[int]:
    """Wrap the ingestion embedder and record how many texts each call embeds."""
    calls: list[int] = []
    real_embed = app.ingestion.embedder.embed

    def counting_embed(texts):
        calls.append(len(texts))
        return real_embed(texts)

    app.ingestion.embedder.embed = counting_embed
    return calls


def test_reingest_skips_unchanged_files(indexed_app):
    calls = _count_embedded_texts(indexed_app)

    summary = indexed_app.ingestion.ingest()

    assert calls == []
    assert summary["unchanged"] == 2
    assert summary["files"] == 0


def test_edited_file_is_reembedded(indexed_app, documents):
    calls = _count_embedded_texts(indexed_app)
    (documents / "api_standard.md").write_text(
        "# API Standard\nEvery call must use TLS 1.3.", encoding="utf-8"
    )

    summary = indexed_app.ingestion.ingest()

    assert summary["files"] == 1
    assert summary["unchanged"] == 1
    assert len(calls) == 1
    assert indexed_app.retriever.search("TLS 1.3")[0].source == "api_standard.md"


def test_deleted_file_is_removed_from_the_index(indexed_app, documents):
    (documents / "api_standard.md").unlink()

    indexed_app.ingestion.ingest()

    assert _indexed_sources(indexed_app) == {"loan_policy.md"}


def test_ingesting_a_subfolder_keeps_files_outside_it(indexed_app, documents):
    (documents / "hr").mkdir()
    (documents / "hr" / "leave.md").write_text("# Leave\nTwenty paid days.", encoding="utf-8")

    indexed_app.ingestion.ingest(documents / "hr")

    assert _indexed_sources(indexed_app) == {"loan_policy.md", "api_standard.md", "hr/leave.md"}


def test_empty_file_is_skipped(app, documents):
    (documents / "empty.md").write_text("   ", encoding="utf-8")

    summary = app.ingestion.ingest()

    assert summary["skipped"] == 1


def test_ingest_rejects_paths_outside_the_documents_folder(app, documents, tmp_path):
    with pytest.raises(ValueError):
        app.ingestion.ingest(tmp_path)


# ---------- Retrieval ----------


def test_search_returns_the_relevant_document_first(indexed_app):
    results = indexed_app.retriever.search("maximum loan-to-value ratio")

    assert results[0].source == "loan_policy.md"
    assert len(results) <= indexed_app.settings.final_top_k


def test_new_documents_are_searchable_right_after_ingest(indexed_app, documents):
    (documents / "holidays.md").write_text(
        "# Holidays\nStaff get twenty paid vacation days per year.", encoding="utf-8"
    )

    indexed_app.ingestion.ingest()

    assert indexed_app.retriever.search("paid vacation days")[0].source == "holidays.md"


def test_search_on_an_empty_index_returns_nothing(app):
    assert app.retriever.search("anything") == []


def test_blank_query_is_rejected(indexed_app):
    with pytest.raises(ValueError):
        indexed_app.retriever.search("   ")
