"""Checks that an answer cites only chunks that were retrieved."""

from __future__ import annotations

import re

from ..models import RetrievedChunk
from .prompts import NO_VALID_CITATION_MESSAGE, NOT_FOUND_MESSAGE

# One chunk ID: exactly 24 hex characters.
CHUNK_ID_RE = re.compile(
    r"(?<![a-f0-9])[a-f0-9]{24}(?![a-f0-9])"
)


# One citation group: brackets around one or more chunk IDs, in any shape a
# small model writes: [[id]], [[id1], [id2]], [id1, id2], [[id1]][[id2]].
# Rewritten to the canonical [[id1]] [[id2]] that the UI turns into [1] [2].
CITATION_GROUP_RE = re.compile(
    r"\[[\[\]\s,;a-f0-9]*\]"
)


# Any [[...]] marker, including malformed IDs the model mistyped.
BRACKET_RE = re.compile(
    r"\[\[([^\[\]]*)\]\]"
)


def _validate_citations(
    answer: str,
    evidence: dict[str, RetrievedChunk]
) -> tuple[str, list[RetrievedChunk]]:

    """
    Keep an answer only when it cites chunks that were actually retrieved.

    Anything else becomes a fixed message, and the model's own words are
    dropped. So a guess written after "not found" ("Tuy nhiên, thông
    thường...") never reaches the user.
    """

    citations = [
        chunk_id
        for group in CITATION_GROUP_RE.findall(answer or "")
        for chunk_id in CHUNK_ID_RE.findall(group)
    ]

    valid_ids = list(
        dict.fromkeys(
            chunk_id
            for chunk_id in citations
            if chunk_id in evidence
        )
    )

    # No evidence means nothing to cite: an answer can only be a guess.
    if not evidence:

        return NOT_FOUND_MESSAGE, []

    if not valid_ids:

        lower_answer = answer.casefold()

        abstention_markers = (
            "not found in the documents",
            "not provided in the documents",
            "documents do not provide",
            "insufficient evidence",
            "could not find",
            "couldn't find",
            "cannot determine from the documents",
            # Vietnamese
            "không tìm thấy",
            "không có thông tin",
            "không đủ thông tin",
            "không đủ bằng chứng",
            "tài liệu không đề cập",
        )

        if any(
            marker in lower_answer
            for marker in abstention_markers
        ):

            return NOT_FOUND_MESSAGE, []

        return NO_VALID_CITATION_MESSAGE, []

    def canonical(match: re.Match) -> str:

        ids = CHUNK_ID_RE.findall(match.group(0))

        if not ids:
            return match.group(0)  # not a citation, e.g. "[1, 2]"

        # Fabricated IDs are dropped; retrieved ones become [[id]].
        return " ".join(
            f"[[{chunk_id}]]"
            for chunk_id in dict.fromkeys(ids)
            if chunk_id in evidence
        )

    # Then remove any [[...]] marker left with a malformed ID.
    cleaned = BRACKET_RE.sub(
        lambda match: (
            match.group(0)
            if match.group(1) in evidence
            else ""
        ),
        CITATION_GROUP_RE.sub(canonical, answer)
    ).strip()

    sources = [
        evidence[chunk_id]
        for chunk_id in valid_ids
    ]

    return cleaned, sources
