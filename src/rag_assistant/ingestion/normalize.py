from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import replace

from ..models import RawDocument

# Byte order mark, zero-width space and soft hyphen: they show nothing on
# screen, but they make equal words compare as different.
INVISIBLE_CHARS = dict.fromkeys(map(ord, "\ufeff\u200b\u00ad"))

# "TT-" at the end of a line and "NHNN" on the next. Only the line break is
# removed: in these documents the hyphen is part of the number (TT-NHNN).
SPLIT_AT_HYPHEN_RE = re.compile(r"(?<=\w)-[ \t]*\n[ \t]*(?=\w)")

# Headers are looked for only in the first lines of a page.
HEADER_LINES = 2

# With fewer pages, a repeated line may just be a coincidence.
MIN_PAGES = 3

PAGE_NUMBER = "#"


def normalize_documents(documents: list[RawDocument]) -> list[RawDocument]:
    """
    Clean the text of ONE file (one item per page) before chunking.

    Case and accents are kept: the embedding model and the citations need
    the original wording.
    """

    texts = _remove_page_headers([
        unicodedata.normalize("NFC", document.text.translate(INVISIBLE_CHARS))
        for document in documents
    ])

    return [
        replace(document, text=SPLIT_AT_HYPHEN_RE.sub("-", text))
        for document, text in zip(documents, texts, strict=True)
    ]


def _shape(line: str) -> str:
    """The line with every number as '#', so 'Page 1' and 'Page 2' are equal."""

    return re.sub(r"\d+", "#", line.strip())


def _on_most_pages(shapes_per_page: list[set[str]]) -> set[str]:

    counts = Counter(shape for shapes in shapes_per_page for shape in shapes)

    return {
        shape
        for shape, count in counts.items()
        if count > len(shapes_per_page) / 2
    }


def _remove_page_headers(pages: list[str]) -> list[str]:
    """
    Remove lines that open most pages, and page numbers at the top or bottom.

    Other repeated lines at the bottom are kept: they can be the end of
    similar footnotes, which are content.
    """

    if len(pages) < MIN_PAGES:
        return pages

    # Blank lines mean nothing to the chunker, so they can go here.
    page_lines = [
        [line for line in page.splitlines() if line.strip()]
        for page in pages
    ]

    headers = _on_most_pages([
        {_shape(line) for line in lines[:HEADER_LINES]}
        for lines in page_lines
    ])

    numbered_at_bottom = PAGE_NUMBER in _on_most_pages([
        {_shape(line) for line in lines[-1:]}
        for lines in page_lines
    ])

    return [
        "\n".join(_without_edges(lines, headers, numbered_at_bottom))
        for lines in page_lines
    ]


def _without_edges(
    lines: list[str],
    headers: set[str],
    numbered_at_bottom: bool
) -> list[str]:

    start = 0

    while start < min(HEADER_LINES, len(lines)) and _shape(lines[start]) in headers:
        start += 1

    body = lines[start:]

    if numbered_at_bottom and body and _shape(body[-1]) == PAGE_NUMBER:
        body = body[:-1]

    return body
