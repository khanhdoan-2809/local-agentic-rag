from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..models import Chunk, RawDocument
from .chunking import _stable_id, chunk_documents

# "Điều 7. Điều kiện vay vốn", "Điều 32a. Nguyên tắc", "Điều 29.48 (được bãi bỏ)"
# (48 is a footnote mark). Not "Điều 7 của Luật này": no dot after the number.
ARTICLE_RE = re.compile(r"^\s*Điều (\d+)[a-zđ]?\.\d*\s+\S")

# "1. ...", or "2.12 ..." with footnote mark 12.
CLAUSE_RE = re.compile(r"^\s*\d+\.\d{0,2}\s")

# With fewer articles, the file is not a law: split it by words.
MIN_ARTICLES = 3

# A word and the page it is on.
Word = tuple[str, int]


@dataclass(slots=True)
class _Article:
    title: str
    page: int
    # The words of each clause (khoản). The first item is the text before clause 1.
    clauses: list[list[Word]] = field(default_factory=lambda: [[]])


def chunk_by_article(
    documents: list[RawDocument],
    chunk_words: int = 180,
    overlap_words: int = 35
) -> list[Chunk]:
    """
    Split the pages of ONE law by article (Điều), and long articles between
    clauses (khoản). Every chunk starts with its article's name.

    Files that are not laws are split by words, as in chunk_documents().
    """

    articles = _find_articles(documents)

    if sum(bool(ARTICLE_RE.match(article.title)) for article in articles) < MIN_ARTICLES:
        return chunk_documents(documents, chunk_words, overlap_words)

    output: list[Chunk] = []

    for article in articles:

        for words in _split(article, chunk_words, overlap_words):

            text = f"Section: {article.title}\n\n" + " ".join(word for word, _ in words)
            source = documents[0].source
            page = words[0][1]
            index = len(output)

            output.append(
                Chunk(
                    chunk_id=_stable_id(source, page, index, text),
                    text=text,
                    source=source,
                    page=page,
                    chunk_index=index,
                    title=documents[0].title,
                )
            )

    return output


def _find_articles(documents: list[RawDocument]) -> list[_Article]:
    """The text before the first article, then every article in order."""

    if not documents:
        return []

    articles = [_Article(documents[0].title or documents[0].source, documents[0].page)]
    last_number = 0
    title_open = False

    for document in documents:

        for line in document.text.splitlines():

            heading = ARTICLE_RE.match(line)

            # Articles only count up. A lower number is another law's article,
            # quoted in a footnote.
            if heading and int(heading[1]) >= last_number:
                last_number = int(heading[1])
                articles.append(_Article(" ".join(line.split()), document.page))
                title_open = True
                continue

            # A long title continues on the next line, in lower case.
            if title_open and line.strip()[:1].islower():
                articles[-1].title += " " + " ".join(line.split())
                continue

            title_open = False

            if CLAUSE_RE.match(line):
                articles[-1].clauses.append([])

            articles[-1].clauses[-1].extend((word, document.page) for word in line.split())

    # Nothing before the first article.
    if not any(articles[0].clauses):
        del articles[0]

    return articles


def _split(article: _Article, chunk_words: int, overlap_words: int) -> list[list[Word]]:
    """Whole clauses together while they fit; one that never fits, by words."""

    parts: list[list[Word]] = [[]]

    for clause in article.clauses:

        if len(parts[-1]) + len(clause) <= chunk_words:
            parts[-1].extend(clause)
        elif len(clause) <= chunk_words:
            parts.append(list(clause))
        else:
            parts.extend(_windows(clause, chunk_words, overlap_words))

    parts = [part for part in parts if part]

    # A repealed article is only a title: keep it, so it can still be found.
    return parts or [[(word, article.page) for word in article.title.split()]]


def _windows(words: list[Word], size: int, overlap: int) -> list[list[Word]]:

    step = size - overlap

    # The last window starts where the one before it did not reach the end.
    return [
        words[start:start + size]
        for start in range(0, max(1, len(words) - overlap), step)
    ]
