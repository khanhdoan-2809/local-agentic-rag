"""Fast, deterministic stand-ins for the slow parts: models and the LLM.

Same idea as an in-memory repository in backend tests: same interface,
no network, no downloads, same result on every run.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np

from rag_assistant.agent import AgenticRAG
from rag_assistant.config import Settings
from rag_assistant.ingestion import DocumentLoader, IngestionPipeline
from rag_assistant.jobs import IngestWorker, MemoryJobQueue
from rag_assistant.models import RetrievedChunk
from rag_assistant.retrieval import ChromaStore, HybridRetriever, IndexVersionSync, tokenize
from rag_assistant.security import ConcurrencyLimit, RateLimiter

FAKE_DIMENSION = 64
EVIDENCE_ID_RE = re.compile(r'<evidence id="([a-f0-9]{24})"')


# ---------- Models ----------


class FakeEmbedder:
    """Hashes words into buckets, so texts that share words get similar vectors."""

    def __init__(self, dimension: int = FAKE_DIMENSION) -> None:
        self.expected_dimension = dimension

    def embed(self, texts: list[str]) -> np.ndarray:
        if any(not text.strip() for text in texts):
            raise ValueError("Embedding input cannot contain empty strings")

        vectors = np.zeros((len(texts), self.expected_dimension), dtype=np.float32)

        for row, text in enumerate(texts):
            for token in tokenize(text):
                digest = hashlib.md5(token.encode("utf-8")).digest()
                bucket = int.from_bytes(digest[:4], "little") % self.expected_dimension
                vectors[row, bucket] += 1.0

            norm = np.linalg.norm(vectors[row])
            if norm:
                vectors[row] /= norm
            else:
                vectors[row, 0] = 1.0  # avoid a zero vector (cosine is undefined)

        return vectors


class FakeReranker:
    """Scores each candidate by how many query words it contains."""

    def rerank(self, query: str, candidates: list[RetrievedChunk]) -> list[RetrievedChunk]:
        query_tokens = set(tokenize(query))
        scored = [
            replace(item, score=float(len(query_tokens & set(tokenize(item.text)))))
            for item in candidates
        ]
        return sorted(scored, key=lambda item: item.score, reverse=True)


class FakeRetriever:
    """Returns fixed results and records every query the agent sent.

    The fake index counts as non-empty unless a test sets chunk_count=0.
    """

    def __init__(self, results: list[RetrievedChunk], chunk_count: int = 10) -> None:
        self.results = results
        self.chunk_count = chunk_count
        self.index_version = "fake-index"
        self.queries: list[str] = []

    def search(self, query: str) -> list[RetrievedChunk]:
        self.queries.append(query)
        return list(self.results)


# ---------- LLM ----------


@dataclass
class FakeFunction:
    name: str
    arguments: str


@dataclass
class FakeToolCall:
    id: str
    function: FakeFunction
    type: str = "function"


@dataclass
class FakeMessage:
    """Looks like the OpenAI SDK message object the agent reads."""

    content: str | None = None
    tool_calls: list[FakeToolCall] | None = None
    role: str = "assistant"

    def model_dump(self, exclude_none: bool = True) -> dict[str, Any]:
        data: dict[str, Any] = {"role": self.role}
        if self.content is not None:
            data["content"] = self.content
        if self.tool_calls:
            data["tool_calls"] = [
                {
                    "id": call.id,
                    "type": call.type,
                    "function": {
                        "name": call.function.name,
                        "arguments": call.function.arguments,
                    },
                }
                for call in self.tool_calls
            ]
        return data


Step = FakeMessage | Callable[[list[dict]], FakeMessage]


def search_call(
    query: str, call_id: str = "call_1", name: str = "search_documents"
) -> FakeMessage:
    """An LLM reply that asks the agent to run one search."""
    arguments = json.dumps({"query": query})
    return FakeMessage(
        tool_calls=[FakeToolCall(id=call_id, function=FakeFunction(name, arguments))]
    )


def answer(text: str) -> FakeMessage:
    """A final LLM reply with no tool calls."""
    return FakeMessage(content=text)


def cite_first_evidence(template: str) -> Callable[[list[dict]], FakeMessage]:
    """A final reply that cites the first chunk ID the agent sent to the LLM.

    Chunk IDs are hashes, so the reply is built when the step runs.
    Use {chunk_id} in the template.
    """

    def step(messages: list[dict]) -> FakeMessage:
        tool_text = next(m["content"] for m in reversed(messages) if m.get("role") == "tool")
        match = EVIDENCE_ID_RE.search(tool_text)
        if match is None:
            raise AssertionError("No evidence was sent to the LLM")
        return FakeMessage(content=template.format(chunk_id=match.group(1)))

    return step


class ScriptedLLM:
    """Replays a fixed script of replies and records every request."""

    def __init__(self, steps: list[Step]) -> None:
        self.steps = list(steps)
        self.calls: list[dict[str, Any]] = []

    def complete(self, messages: list[dict], tools: list[dict] | None = None):
        self.calls.append({"messages": [dict(m) for m in messages], "tools": tools})

        if not self.steps:
            raise RuntimeError("ScriptedLLM has no replies left (simulated LLM failure)")

        step = self.steps.pop(0)
        message = step(messages) if callable(step) else step
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


# ---------- Wiring ----------


def make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    """Settings for tests. They never read .env, so local config can't change results."""
    values: dict[str, Any] = {
        # Nothing listens on port 9, so a test can never reach a real LLM by accident.
        "ollama_base_url": "http://127.0.0.1:9/v1",
        "ollama_api_key": "test",
        "ollama_model": "test-model",
        "embedding_model": "fake-hash-embedder",
        "embedding_dimension": FAKE_DIMENSION,
        "embedding_batch_size": 8,
        "reranker_model": "fake-overlap-reranker",
        "chroma_path": tmp_path / "chroma",
        "chroma_collection": "test",
        "documents_path": tmp_path / "documents",
        "chunk_words": 40,
        "chunk_overlap_words": 5,
        "dense_top_k": 10,
        "bm25_top_k": 10,
        "rerank_candidates": 10,
        "final_top_k": 3,
        "max_agent_tool_calls": 3,
        "max_history_messages": 10,
        "llm_timeout_seconds": 5,
    }
    values.update(overrides)
    return Settings(**values)


def build_app(settings: Settings, llm: ScriptedLLM | None = None) -> SimpleNamespace:
    """Same wiring as Application, with fakes for the slow parts.

    The Chroma store is real (in a temp folder), so storage bugs still show up.
    """
    settings.documents_path.mkdir(parents=True, exist_ok=True)

    embedder = FakeEmbedder(settings.embedding_dimension)
    store = ChromaStore(
        path=settings.chroma_path,
        collection_name=settings.chroma_collection,
        embedding_model=settings.embedding_model,
        embedding_dimension=settings.embedding_dimension,
    )
    retriever = HybridRetriever(
        store=store,
        embedder=embedder,
        reranker=FakeReranker(),
        dense_top_k=settings.dense_top_k,
        bm25_top_k=settings.bm25_top_k,
        rerank_candidates=settings.rerank_candidates,
        final_top_k=settings.final_top_k,
    )
    # No Redis in unit tests: one process, so syncing is a no-op.
    index_sync = IndexVersionSync(None, retriever=retriever, store=store)
    ingestion = IngestionPipeline(
        settings=settings,
        loader=DocumentLoader(),
        embedder=embedder,
        store=store,
        retriever=retriever,
        index_sync=index_sync,
    )
    agent = AgenticRAG(settings=settings, retriever=retriever, llm=llm or ScriptedLLM([]))
    job_queue = MemoryJobQueue()

    return SimpleNamespace(
        settings=settings,
        redis=None,  # as Application without REDIS_URL
        db_engine=None,  # as Application without DATABASE_URL
        access_tokens=None,
        auth_cache=None,  # as Application with AUTH_CACHE_TTL_SECONDS=0
        embedder=embedder,
        store=store,
        retriever=retriever,
        ingestion=ingestion,
        index_sync=index_sync,
        job_queue=job_queue,
        ingest_worker=IngestWorker(job_queue, ingestion, index_sync, poll_seconds=0.05),
        agent=agent,
        rate_limiter=RateLimiter(settings.rate_limit_per_minute),
        chat_slots=ConcurrencyLimit(settings.max_concurrent_chats),
    )