"""Quality gate: retrieval must still find the right file for the golden questions.

Uses the real sample documents and questions.json with the fake models, so it
runs in seconds. It catches pipeline bugs (chunking, BM25, fusion, wiring), not
embedding-model quality.
"""

from __future__ import annotations

from pathlib import Path

from fakes import build_app, make_settings

from rag_assistant.evaluation import evaluate_retrieval

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MIN_HIT_RATE = 1.0
MIN_MRR = 0.75


def test_retrieval_quality_on_sample_documents(tmp_path):
    settings = make_settings(
        tmp_path,
        documents_path=PROJECT_ROOT / "data" / "documents",
        chunk_words=180,
        chunk_overlap_words=35,
        final_top_k=6,
    )
    app = build_app(settings)
    app.ingestion.ingest()

    report = evaluate_retrieval(
        app.retriever,
        PROJECT_ROOT / "data" / "evaluation" / "questions.json",
        top_k=6,
    )

    assert report["hit_rate_at_6"] >= MIN_HIT_RATE, report
    assert report["mrr"] >= MIN_MRR, report
