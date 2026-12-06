from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from collections.abc import Iterable

from ..models import Chunk, RawDocument

HEADING_RE = re.compile(
    r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$"
)

def _stable_id(
    source: str,
    page: int,
    chunk_index: int,
    text: str
) -> str:

    raw = (
        f"{source}|{page}|{chunk_index}|{text}"
        .encode("utf-8")
    )

    return hashlib.sha256(raw).hexdigest()[:24]

def chunk_documents(
        documents: Iterable[RawDocument],
        chunk_words: int = 180,
        overlap_words: int = 35
) -> list[Chunk]:
    """Split by Markdown section and word budget, retaining overlap."""
    if (
            chunk_words < 1
            or overlap_words < 0
            or overlap_words >= chunk_words
    ):
        raise ValueError(
            "Require chunk_words >= 1 and "
            "0 <= overlap_words < chunk_words"
        )

    output: list[Chunk] = []

    for document in documents:

        section_words: dict[str, list[str]] = defaultdict(list)

        current_section = document.title or document.source

        for line in document.text.splitlines():
            heading_match = HEADING_RE.match(line)

            if heading_match:
                current_section = heading_match.group(1).strip()
                continue

            section_words[current_section].extend(line.split())

        chunk_index = 0

        for section, words in section_words.items():

            if not words:
                continue

            start = 0

            while start < len(words):
                end = min(len(words), start + chunk_words)

                body = " ".join(words[start:end]).strip()

                text = (f"Section: {section}\n\n{body}" if section else body)

                output.append(
                    Chunk(
                        chunk_id=_stable_id(
                            document.source,
                            document.page,
                            chunk_index,
                            text
                        ),
                        text=text,
                        source=document.source,
                        page=document.page,
                        chunk_index=chunk_index,
                        title=document.title
                    )
                )

                chunk_index += 1

                if end == len(words):
                    break

                start = end - overlap_words

    return output
