"""Fast, deterministic stand-ins for the slow parts: models and the LLM.

Same idea as an in-memory repository in backend tests: same interface,
no network, no downloads, same result on every run.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from rag_assistant.agent import AgenticRAG
from rag_assistant.config import Settings
from rag_assistant.ingestion import DocumentLoader, IngestionPipeline
from rag_assistant.jobs import QUEUED, IngestWorker, Job, QueueStats
from rag_assistant.models import CitedSource, Conversation, RetrievedChunk, Turn
from rag_assistant.retrieval import ChromaStore, HybridRetriever, IndexVersionSync, tokenize
from rag_assistant.security import ConcurrencyLimit, RateLimiter
from rag_assistant.usage import UsageLog
from rag_shared.db.audit import Actor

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


def ask_user_call(question: str) -> FakeMessage:
    """An LLM reply that wants to ask the user something."""
    arguments = json.dumps({"question": question})
    return FakeMessage(
        tool_calls=[FakeToolCall(id="call_ask", function=FakeFunction("ask_user", arguments))]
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


# ---------- Redis ----------


class FakeRedis:
    """The few commands IndexVersionSync and RateLimiter send. Nothing expires."""

    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}

    def get(self, key: str) -> bytes | None:
        return self.data.get(key)

    def set(self, key: str, value: str) -> None:
        self.data[key] = value.encode()

    def incr(self, key: str) -> int:
        count = int(self.data.get(key, b"0")) + 1
        self.set(key, str(count))
        return count

    def pipeline(self) -> SimpleNamespace:
        results: list[Any] = []
        return SimpleNamespace(
            incr=lambda key: results.append(self.incr(key)),
            expire=lambda key, seconds: results.append(True),
            execute=lambda: results,
        )


def make_limiter(limit_per_minute: int) -> RateLimiter:
    return RateLimiter(limit_per_minute, redis=cast(Any, FakeRedis()))


class FakeMemory:
    """RedisSessionMemory without Redis."""

    def __init__(self, max_messages: int = 10) -> None:
        self.max_messages = max_messages
        self.sessions: dict[str, list[Turn]] = {}
        self.updated_at: dict[str, float] = {}

    def get(self, session_id: str) -> list[dict[str, str]]:
        return [
            message
            for turn in self.turns(session_id)
            for message in (
                {"role": "user", "content": turn.question},
                {"role": "assistant", "content": turn.answer},
            )
        ][-self.max_messages :]

    def turns(self, session_id: str) -> list[Turn]:
        return list(self.sessions.get(session_id, []))

    def append_turn(
        self,
        session_id: str,
        user: str,
        assistant: str,
        sources: Sequence[RetrievedChunk] = (),
        only_existing: bool = False,
    ) -> None:
        if only_existing and session_id not in self.sessions:
            return

        cited = [CitedSource(s.chunk_id, s.source, s.page, s.score) for s in sources]
        self.sessions.setdefault(session_id, []).append(Turn(user, assistant, cited))
        self.updated_at[session_id] = time.time()

    def delete(self, session_id: str) -> bool:
        return self.sessions.pop(session_id, None) is not None

    def list_sessions(self, client: str, limit: int = 50) -> list[Conversation]:
        mine = [key for key in self.sessions if key.startswith(f"{client}:")]
        mine.sort(key=self.updated_at.__getitem__, reverse=True)
        return [
            Conversation(
                session_id=key.removeprefix(f"{client}:"),
                last_question=self.sessions[key][-1].question,
                updated_at=self.updated_at[key],
            )
            for key in mine[:limit]
        ]


class FakePauses:
    """PausedQuestions without PostgreSQL."""

    def __init__(self) -> None:
        self.states: dict[str, bytes] = {}

    def load(self, session_id: str) -> bytes | None:
        return self.states.get(session_id)

    def save(self, session_id: str, state: bytes) -> None:
        self.states[session_id] = state

    def delete(self, session_id: str, state: bytes) -> None:
        if self.states.get(session_id) == state:
            del self.states[session_id]

    def discard(self, session_id: str) -> bool:
        return self.states.pop(session_id, None) is not None


class FakeJobQueue:
    """RedisJobQueue without Redis. Callers get copies, as they do from Redis."""

    def __init__(self) -> None:
        self.jobs: dict[str, Job] = {}
        self.waiting: list[str] = []
        self.claimed: list[str] = []
        self.dead: list[str] = []
        self.alive_until = 0.0

    def submit(self, job: Job) -> None:
        self.jobs[job.id] = replace(job)
        self.waiting.append(job.id)

    def claim(self) -> Job | None:
        if not self.waiting:
            return None
        job_id = self.waiting.pop(0)
        self.claimed.append(job_id)
        self.jobs[job_id].start()
        return replace(self.jobs[job_id])

    def finish(self, job: Job, dead_letter: bool = False) -> None:
        self.jobs[job.id] = replace(job)
        self.claimed.remove(job.id)
        if dead_letter:
            self.dead.append(job.id)

    def get(self, job_id: str) -> Job | None:
        job = self.jobs.get(job_id)
        return replace(job) if job else None

    def stats(self) -> QueueStats:
        now = time.time()
        oldest = self.jobs[self.waiting[0]].created_at if self.waiting else now
        started = self.jobs[self.claimed[0]].started_at if self.claimed else now
        return QueueStats(
            queued=len(self.waiting),
            running=len(self.claimed),
            dead_letter=len(self.dead),
            oldest_wait_seconds=now - oldest,
            current_run_seconds=now - (started or now),
            worker_alive=self.worker_alive(),
        )

    def dead_letters(self, limit: int = 50) -> list[Job]:
        return [replace(self.jobs[job_id]) for job_id in self.dead[::-1][:limit]]

    def find_dead_letter(self, job_id: str) -> Job | None:
        return self.get(job_id) if job_id in self.dead else None

    def retry_dead_letter(self, job_id: str, client: str) -> Job | None:
        if job_id not in self.dead:
            return None
        self.dead.remove(job_id)
        job = Job.new(client, self.jobs[job_id].relative_path)
        self.submit(job)
        return job

    def queued_count(self) -> int:
        return len(self.waiting)

    def find_queued(self, client: str, relative_path: str) -> Job | None:
        for job in [self.jobs[job_id] for job_id in list(self.waiting)]:
            if (job.client, job.relative_path) == (client, relative_path):
                return replace(job)
        return None

    def requeue_abandoned(self) -> int:
        abandoned, self.claimed = self.claimed, []
        for job_id in abandoned:
            self.jobs[job_id].status = QUEUED
        self.waiting[:0] = abandoned
        return len(abandoned)

    def worker_heartbeat(self, ttl_seconds: float) -> None:
        self.alive_until = time.monotonic() + ttl_seconds

    def worker_stopped(self) -> None:
        self.alive_until = 0.0

    def worker_alive(self) -> bool:
        return time.monotonic() < self.alive_until


class FakeIngestAudit:
    """IngestAudit without a database: keeps who asked for which path."""

    def __init__(self) -> None:
        self.rows: list[tuple[Actor, str]] = []

    def record(self, actor: Actor, relative_path: str) -> None:
        self.rows.append((actor, relative_path))


class FakeCache:
    """RedisCache without Redis: a dict, and a clock the test can move."""

    def __init__(self, ttl_seconds: int = 30, clock: Callable[[], float] = time.monotonic) -> None:
        self.ttl_seconds = ttl_seconds
        self.clock = clock
        self.data: dict[str, tuple[float, Any]] = {}
        self.reads = 0

    def get(self, key: str) -> Any | None:
        self.reads += 1
        expires_at, value = self.data.get(key, (0.0, None))
        return value if self.clock() < expires_at else None

    def get_many(self, keys: list[str]) -> list[Any | None]:
        return [self.get(key) for key in keys]

    def set(self, key: str, value: Any) -> None:
        self.data[key] = (self.clock() + self.ttl_seconds, value)

    def set_many(self, items: dict[str, Any]) -> None:
        for key, value in items.items():
            self.set(key, value)

    def delete(self, key: str) -> None:
        self.data.pop(key, None)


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
        "login_rate_limit_per_minute": 0,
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
    index_sync = IndexVersionSync(cast(Any, FakeRedis()), retriever=retriever, store=store)
    ingestion = IngestionPipeline(
        settings=settings,
        loader=DocumentLoader(),
        embedder=embedder,
        store=store,
        retriever=retriever,
        index_sync=index_sync,
    )
    agent = AgenticRAG(
        settings=settings,
        retriever=retriever,
        llm=llm or ScriptedLLM([]),
        memory=FakeMemory(settings.max_history_messages),
    )
    job_queue = FakeJobQueue()

    return SimpleNamespace(
        settings=settings,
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
        rate_limiter=make_limiter(settings.rate_limit_per_minute),
        login_rate_limiter=make_limiter(settings.login_rate_limit_per_minute),
        refresh_rate_limiter=make_limiter(settings.refresh_rate_limit_per_minute),
        ingest_audit=FakeIngestAudit(),
        usage_log=UsageLog(None),
        chat_slots=ConcurrencyLimit(settings.max_concurrent_chats),
    )