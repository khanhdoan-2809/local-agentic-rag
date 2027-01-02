from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class RawDocument:
    source: str
    text: str
    page: int = 0
    title: str = ""

@dataclass(slots=True)
class Chunk:
    chunk_id: str
    text: str
    source: str
    page: int
    chunk_index: int
    title: str

    def metadata(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "page": self.page,
            "chunk_index": self.chunk_index,
            "title": self.title,
        }

@dataclass(slots=True)
class RetrievedChunk:
    chunk_id: str
    text: str
    source: str
    page: int
    score: float
    title: str = ""

    def citation_label(self) -> str:
        location = f", page {self.page}" if self.page > 0 else ""
        return f"{self.source}{location}"

@dataclass(slots=True)
class Activity:
    action: str
    query: str = ""
    result_count: int = 0
    detail: str = ""

@dataclass(slots=True)
class AgentResult:
    answer: str
    session_id: str
    activities: list[Activity] = field(default_factory=list)
    sources: list[RetrievedChunk] = field(default_factory=list)
    # Answer cache: hit | chat_hit | miss | chat_miss | off | not_checked.
    cache_status: str = "not_checked"
    # True: `answer` is a question to the user, and the next message is the reply.
    awaiting_reply: bool = False

@dataclass(slots=True)
class Conversation:
    session_id: str
    last_question: str
    updated_at: float

@dataclass(slots=True)
class CitedSource:
    """A RetrievedChunk without its text."""

    chunk_id: str
    source: str
    page: int
    score: float

@dataclass(slots=True)
class Turn:
    question: str
    answer: str
    sources: list[CitedSource] = field(default_factory=list)
