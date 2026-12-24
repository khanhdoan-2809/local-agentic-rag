from __future__ import annotations

import json
import sys

import pytest

from rag_assistant import cli
from rag_assistant.config import _chunk_by_from_env


@pytest.fixture
def questions(tmp_path):
    path = tmp_path / "questions.json"
    path.write_text(
        json.dumps(
            [{"id": "tls", "question": "TLS version", "expected_sources": ["api_standard.md"]}]
        ),
        encoding="utf-8",
    )
    return path


def run_eval(monkeypatch, capsys, app, questions, *args: str) -> dict:
    monkeypatch.setattr(cli, "Application", lambda: app)
    monkeypatch.setattr(sys, "argv", ["local-rag", "eval", "--file", str(questions), *args])
    cli.main()
    return json.loads(capsys.readouterr().out)


def test_saved_report_has_the_settings_and_compares_equal(
    monkeypatch, capsys, indexed_app, questions, tmp_path
):
    saved = tmp_path / "run.json"

    report = run_eval(monkeypatch, capsys, indexed_app, questions, "--save", str(saved))
    diff = run_eval(monkeypatch, capsys, indexed_app, questions, "--compare", str(saved))

    assert json.loads(saved.read_text(encoding="utf-8")) == report
    assert report["settings"]["chunk_words"] == indexed_app.settings.chunk_words
    assert report["index_version"] == indexed_app.retriever.index_version
    assert {metric["change"] for metric in diff["metrics"].values()} == {0.0}


def test_comparing_different_questions_is_a_clear_error(
    monkeypatch, capsys, indexed_app, questions, tmp_path
):
    saved = tmp_path / "run.json"
    run_eval(monkeypatch, capsys, indexed_app, questions, "--save", str(saved))
    questions.write_text(questions.read_text().replace("TLS version", "TLS"), encoding="utf-8")

    with pytest.raises(SystemExit, match="different questions"):
        run_eval(monkeypatch, capsys, indexed_app, questions, "--compare", str(saved))


def test_chunk_by_is_validated(monkeypatch):
    monkeypatch.setenv("CHUNK_BY", "Article")
    assert _chunk_by_from_env() == "article"

    monkeypatch.setenv("CHUNK_BY", "sentence")
    with pytest.raises(ValueError, match="CHUNK_BY"):
        _chunk_by_from_env()
