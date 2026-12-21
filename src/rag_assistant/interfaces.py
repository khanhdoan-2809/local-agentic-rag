"""The seams of the app: what each part needs from the parts it calls.

Like interfaces in Java or Go. A class satisfies a Protocol just by having the
right methods and attributes (structural typing): no inheritance, no
registration. That is why OllamaChatClient and BedrockChatClient are both a
ChatClient, and why the fakes in tests/fakes.py can stand in for the real
models: pyright checks that each one has the shape its caller asks for.

Declare a parameter with the Protocol (`llm: ChatClient`), not one concrete
class (`llm: OllamaChatClient`). The caller then depends only on what it uses.
"""

from __future__ import annotations

from typing import Any, Protocol

import numpy as np

from .models import RetrievedChunk


class ChatClient(Protocol):
    """An OpenAI-compatible chat API: Ollama, Bedrock, or a scripted fake."""

    def complete(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
    ) -> Any:
        """Return an object shaped like the OpenAI SDK response:
        response.choices[0].message, with .content and .tool_calls."""
        ...


class Embedder(Protocol):
    """Turns texts into one normalized vector each."""

    # A read-only property here, so both a plain attribute (LocalEmbedder)
    # and a @property (CachedEmbedder) satisfy it.
    @property
    def expected_dimension(self) -> int: ...

    def embed(self, texts: list[str]) -> np.ndarray:
        """Shape (len(texts), expected_dimension), dtype float32."""
        ...


class Reranker(Protocol):
    """Reorders search candidates by relevance to the query, best first."""

    def rerank(
        self,
        query: str,
        candidates: list[RetrievedChunk],
    ) -> list[RetrievedChunk]: ...


class DocumentStore(Protocol):
    """What search needs from the vector database (ChromaStore)."""

    def get_all(self) -> list[dict[str, Any]]:
        """Every chunk: {"id", "text", "metadata"}."""
        ...

    def dense_search(self, vector: np.ndarray, top_k: int) -> list[dict[str, Any]]:
        """The top_k chunks nearest to the vector, nearest first."""
        ...


class Retriever(Protocol):
    """What the agent needs from search."""

    @property
    def chunk_count(self) -> int:
        """Number of indexed chunks. 0 means nothing was ingested yet."""
        ...

    @property
    def index_version(self) -> str:
        """Changes whenever the indexed content changes (part of cache keys)."""
        ...

    def search(self, query: str) -> list[RetrievedChunk]: ...


class SessionStore(Protocol):
    """Chat history per session: in memory (SessionMemory), or in Redis
    (RedisSessionMemory) so every worker and a restarted API see it."""

    def get(self, session_id: str) -> list[dict[str, str]]:
        """The last messages, oldest first: [{"role", "content"}, ...]."""
        ...

    def append_turn(self, session_id: str, user: str, assistant: str) -> None:
        """Remember one question and its answer."""
        ...


class Cache(Protocol):
    """A key-value cache: TTLCache (in memory) or RedisCache (shared)."""

    def get(self, key: str) -> Any | None: ...

    def get_many(self, keys: list[str]) -> list[Any | None]: ...

    def set(self, key: str, value: Any) -> None: ...

    def set_many(self, items: dict[str, Any]) -> None: ...

    def stats(self) -> dict[str, Any]: ...
