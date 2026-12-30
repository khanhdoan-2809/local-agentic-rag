from __future__ import annotations

import pytest
from fakes import build_app, make_settings

from rag_assistant.config import _chunk_by_from_env
from rag_assistant.ingestion import chunk_by_article, chunk_documents
from rag_assistant.models import Chunk, RawDocument


def test_chunk_by_is_validated(monkeypatch):
    monkeypatch.setenv("CHUNK_BY", "Article")
    assert _chunk_by_from_env() == "article"

    monkeypatch.setenv("CHUNK_BY", "sentence")
    with pytest.raises(ValueError, match="CHUNK_BY"):
        _chunk_by_from_env()


def _law(*pages: str) -> list[RawDocument]:
    return [
        RawDocument(source="law.pdf", text=text, page=number, title="law")
        for number, text in enumerate(pages, start=1)
    ]


def _section(chunk: Chunk) -> str:
    return chunk.text.split("\n\n", 1)[0]


def _body(chunk: Chunk) -> str:
    return chunk.text.split("\n\n", 1)[1]


SHORT_LAW = "Điều 1. Phạm vi\nMột\nĐiều 2. Đối tượng\nHai\nĐiều 3. Áp dụng\nBa"


def test_each_article_becomes_a_chunk_named_after_it():
    chunks = chunk_by_article(_law(SHORT_LAW))

    assert [(_section(c), _body(c)) for c in chunks] == [
        ("Section: Điều 1. Phạm vi", "Một"),
        ("Section: Điều 2. Đối tượng", "Hai"),
        ("Section: Điều 3. Áp dụng", "Ba"),
    ]


def test_an_article_continues_across_a_page_break():
    chunks = chunk_by_article(
        _law("Điều 1. Một\nA b", "c d\nĐiều 2. Hai\nE\nĐiều 3. Ba\nF")
    )

    assert _body(chunks[0]) == "A b c d"
    assert [chunk.page for chunk in chunks] == [1, 2, 2]  # the page it starts on


def test_a_title_on_two_lines_is_joined():
    chunks = chunk_by_article(
        _law("Điều 1. Góp vốn giữa các công\nty con\n1. Không được\n" + "Điều 2. Hai\nX\nĐiều 3. Ba\nY")
    )

    assert _section(chunks[0]) == "Section: Điều 1. Góp vốn giữa các công ty con"
    assert _body(chunks[0]) == "1. Không được"


def test_a_long_article_is_split_between_clauses_and_keeps_its_name():
    text = "Điều 1. Dài\n1. a a a\n2.12 b b b\n3. c c c\nĐiều 2. Hai\nX\nĐiều 3. Ba\nY"

    chunks = chunk_by_article(_law(text), chunk_words=8, overlap_words=2)

    assert [_body(c) for c in chunks[:2]] == ["1. a a a 2.12 b b b", "3. c c c"]
    assert {_section(c) for c in chunks[:2]} == {"Section: Điều 1. Dài"}


def test_a_clause_over_the_limit_falls_back_to_word_windows():
    words = " ".join(f"w{i}" for i in range(20))

    chunks = chunk_by_article(
        _law(f"Điều 1. Dài\n1. {words}\nĐiều 2. Hai\nX\nĐiều 3. Ba\nY"),
        chunk_words=10,
        overlap_words=3,
    )
    bodies = [_body(c).split() for c in chunks if "Điều 1." in c.text]

    assert all(len(body) <= 10 for body in bodies)
    assert bodies[1][:3] == bodies[0][-3:]
    assert bodies[-1][-1] == "w19"


def test_references_and_quoted_articles_do_not_start_a_section():
    text = (
        "Điều 1. Một\nTheo quy định tại\nĐiều 7 của Luật này\n"
        "Điều 2. Hai\nX\nĐiều 3. Ba\nY\n"
        # From another law, quoted in a footnote: the number goes backwards.
        "Điều 2. Hiệu lực\nz"
    )

    chunks = chunk_by_article(_law(text))

    assert len(chunks) == 3
    assert _body(chunks[0]) == "Theo quy định tại Điều 7 của Luật này"
    assert _body(chunks[2]) == "Y Điều 2. Hiệu lực z"


def test_inserted_and_repealed_articles_are_kept():
    text = "Điều 32. Một\nA\nĐiều 32a. Hai\nB\nĐiều 32đ.53 (được bãi bỏ)\nĐiều 33. Bốn\nC"

    chunks = chunk_by_article(_law(text))

    assert len(chunks) == 4
    assert "(được bãi bỏ)" in _body(chunks[2])  # no text of its own, but still findable


def test_text_before_the_first_article_is_kept():
    chunks = chunk_by_article(_law("LUẬT CÁC TỔ CHỨC TÍN DỤNG\n" + SHORT_LAW))

    assert chunks[0].text == "Section: law\n\nLUẬT CÁC TỔ CHỨC TÍN DỤNG"


def test_documents_without_articles_are_chunked_by_words_as_before():
    documents = [RawDocument(source="a.md", text="# Intro\nhello\n# Rates\nfive", title="a")]

    assert chunk_by_article(documents) == chunk_documents(documents)
    assert chunk_by_article([]) == []


def test_chunk_ids_are_unique_and_stable():
    first = chunk_by_article(_law(SHORT_LAW))

    assert [c.chunk_id for c in first] == [c.chunk_id for c in chunk_by_article(_law(SHORT_LAW))]
    assert len({c.chunk_id for c in first}) == len(first)


def test_ingest_uses_the_chunk_by_setting(tmp_path):
    settings = make_settings(tmp_path, chunk_by="article")
    app = build_app(settings)
    (settings.documents_path / "law.txt").write_text(SHORT_LAW, encoding="utf-8")

    app.ingestion.ingest()

    texts = {record["text"] for record in app.store.get_all()}
    assert "Section: Điều 2. Đối tượng\n\nHai" in texts
