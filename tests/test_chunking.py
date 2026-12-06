from __future__ import annotations

import pytest

from rag_assistant.ingestion import chunk_documents
from rag_assistant.models import RawDocument


def _doc(text: str, source: str = "doc.md") -> RawDocument:
    return RawDocument(source=source, text=text, title="doc")


def _body_words(chunk) -> list[str]:
    """Chunk text is 'Section: <name>\\n\\n<body>'; return the body words."""
    return chunk.text.split("\n\n", 1)[1].split()


def test_each_markdown_section_becomes_its_own_chunk():
    chunks = chunk_documents([_doc("# Intro\nhello world\n# Rates\nrate is five percent")])

    assert [c.text.splitlines()[0] for c in chunks] == ["Section: Intro", "Section: Rates"]


def test_long_section_is_split_with_overlap():
    words = [f"w{i}" for i in range(25)]

    chunks = chunk_documents([_doc(" ".join(words))], chunk_words=10, overlap_words=3)
    bodies = [_body_words(c) for c in chunks]

    assert all(len(body) <= 10 for body in bodies)
    assert bodies[1][:3] == bodies[0][-3:]  # the overlap is carried into the next chunk
    assert bodies[-1][-1] == "w24"  # nothing is lost at the end


def test_chunk_ids_are_stable_and_unique():
    doc = _doc("# A\none two three\n# B\nfour five six")

    first = chunk_documents([doc])
    second = chunk_documents([doc])

    assert [c.chunk_id for c in first] == [c.chunk_id for c in second]
    assert len({c.chunk_id for c in first}) == len(first)
    assert all(len(c.chunk_id) == 24 for c in first)


def test_empty_document_produces_no_chunks():
    assert chunk_documents([_doc("   \n\n")]) == []


@pytest.mark.parametrize(("chunk_words", "overlap_words"), [(0, 0), (10, 10), (10, -1)])
def test_invalid_sizes_are_rejected(chunk_words, overlap_words):
    with pytest.raises(ValueError):
        chunk_documents([_doc("text")], chunk_words=chunk_words, overlap_words=overlap_words)
