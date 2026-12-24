from __future__ import annotations

import unicodedata

from rag_assistant.ingestion import chunk_documents, normalize_documents
from rag_assistant.models import RawDocument
from rag_assistant.retrieval import tokenize


def _file(text: str) -> RawDocument:
    return RawDocument(source="doc.md", text=text, title="doc")


def _pages(*texts: str) -> list[RawDocument]:
    return [
        RawDocument(source="law.pdf", text=text, page=number, title="law")
        for number, text in enumerate(texts, start=1)
    ]


def _words(document: RawDocument) -> str:
    return " ".join(document.text.split())


# ---------- Characters ----------


def test_text_becomes_nfc():
    [document] = normalize_documents([_file(unicodedata.normalize("NFD", "tuổi vay vốn"))])

    assert document.text == "tuổi vay vốn"


def test_byte_order_mark_does_not_hide_the_first_heading():
    [chunk] = chunk_documents(normalize_documents([_file("\ufeff# Lãi suất\nnăm phần trăm")]))

    assert chunk.text.startswith("Section: Lãi suất\n")


def test_invisible_characters_are_removed():
    [document] = normalize_documents([_file("lãi\u200b su\u00adất")])

    assert document.text == "lãi suất"


def test_case_and_accents_are_kept():
    [document] = normalize_documents([_file("Điều 7. Lãi suất")])

    assert document.text == "Điều 7. Lãi suất"


# ---------- Hyphens at the end of a line ----------


def test_document_number_split_across_lines_is_joined():
    [document] = normalize_documents([_file("Thông tư số 06/2023/TT- \nNHNN sửa đổi")])

    assert document.text == "Thông tư số 06/2023/TT-NHNN sửa đổi"
    assert "tt-nhnn" in tokenize(document.text)


def test_dashes_and_markdown_lists_are_left_alone():
    text = "Độc lập -\nTự do\n- một\n- hai"

    [document] = normalize_documents([_file(text)])

    assert document.text == text


# ---------- Page headers and page numbers ----------


def test_repeated_header_and_page_number_are_removed():
    # As in the Luật PDF: the two lines swap places, and the issue number changes.
    pages = _pages(
        "CÔNG BÁO/Số 1183 + 1184\n19\nĐiều 1. Phạm vi",
        " \n20\nCÔNG BÁO/Số 1183 + 1184\nĐiều 2. Đối tượng",
        "CÔNG BÁO/Số 1185 + 1186\n21\nĐiều 3. Áp dụng",
        "22\nCÔNG BÁO/Số 1185 + 1186\nĐiều 4. Giải thích",
    )

    assert [_words(page) for page in normalize_documents(pages)] == [
        "Điều 1. Phạm vi",
        "Điều 2. Đối tượng",
        "Điều 3. Áp dụng",
        "Điều 4. Giải thích",
    ]


def test_page_number_at_the_bottom_is_removed():
    pages = _pages("một\n1", "hai\n2", "ba\n3")

    assert [_words(page) for page in normalize_documents(pages)] == ["một", "hai", "ba"]


def test_repeated_footnote_text_at_the_bottom_is_kept():
    # As in the Thông tư PDF: most pages end with a footnote that differs only
    # by its date. It is content, not a page footer.
    pages = _pages(
        "một\nhai\ncó hiệu lực kể từ ngày 01/7/2024.",
        "ba\nbốn\ncó hiệu lực kể từ ngày 01/9/2023.",
        "năm\nsáu\ncó hiệu lực kể từ ngày 15/8/2026.",
    )

    for page in normalize_documents(pages):
        assert "có hiệu lực kể từ ngày" in page.text


def test_header_text_inside_the_body_is_kept():
    pages = _pages(
        "CÔNG BÁO\nmột\nhai\nba\nCÔNG BÁO\nbốn",
        "CÔNG BÁO\nnăm",
        "CÔNG BÁO\nsáu",
    )

    assert _words(normalize_documents(pages)[0]) == "một hai ba CÔNG BÁO bốn"


def test_short_documents_keep_their_first_lines():
    # Two pages are too few to tell a header from a coincidence.
    pages = _pages("Lãi suất\nmột", "Lãi suất\nhai")

    assert [_words(page) for page in normalize_documents(pages)] == ["Lãi suất một", "Lãi suất hai"]


# ---------- The whole step ----------


def test_source_and_page_are_kept_and_the_input_is_not_changed():
    pages = _pages("H 1\nmột", "H 2\nhai", "H 3\nba")

    result = normalize_documents(pages)

    assert [(page.source, page.page) for page in result] == [
        ("law.pdf", 1),
        ("law.pdf", 2),
        ("law.pdf", 3),
    ]
    assert pages[0].text == "H 1\nmột"


def test_ingest_normalizes_and_an_nfd_question_still_matches(app, documents):
    text = "# Vay vốn\nKhách hàng phải đủ mười tám tuổi."
    (documents / "nfd.md").write_text(
        "\ufeff" + unicodedata.normalize("NFD", text), encoding="utf-8"
    )

    app.ingestion.ingest()

    [record] = [r for r in app.store.get_all() if r["metadata"]["source"] == "nfd.md"]
    assert record["text"] == "Section: Vay vốn\n\nKhách hàng phải đủ mười tám tuổi."

    question = unicodedata.normalize("NFD", "mười tám tuổi")
    assert app.retriever.search(question)[0].source == "nfd.md"


def test_search_normalizes_the_question_before_embedding(indexed_app, monkeypatch):
    seen: list[str] = []
    real_embed = indexed_app.retriever.embedder.embed

    def recording_embed(texts):
        seen.extend(texts)
        return real_embed(texts)

    monkeypatch.setattr(indexed_app.retriever.embedder, "embed", recording_embed)

    indexed_app.retriever.search(unicodedata.normalize("NFD", "tuổi vay vốn"))

    assert seen == ["tuổi vay vốn"]
