from __future__ import annotations

import logging
import time

from .agent import AgenticRAG, OllamaChatClient, RedisSessionMemory, SessionMemory
from .agent.bedrock_llm import BedrockChatClient
from .auth.tokens import AccessTokens
from .cache import (
    ANSWER_NAMESPACE,
    AUTH_NAMESPACE,
    EMBEDDING_NAMESPACE,
    CachedEmbedder,
    create_cache,
    create_redis_client,
    dump_answer,
    dump_principal,
    dump_vector,
    load_answer,
    load_principal,
    load_vector,
)
from .config import Settings
from .db import create_db_engine
from .ingestion import DocumentLoader, IngestionPipeline
from .jobs import IngestWorker, create_job_queue
from .models import RetrievedChunk
from .observability import log_fields
from .retrieval import (
    ChromaStore,
    CrossEncoderReranker,
    HybridRetriever,
    IndexVersionSync,
    LocalEmbedder,
)
from .security import ConcurrencyLimit, RateLimiter

logger = logging.getLogger(__name__)


class Application:
    """
    Composition root:
    create each expensive local component only once.
    """

    def __init__(
        self,
        settings: Settings | None = None
    ) -> None:

        self.settings = settings or Settings.from_env()

        self.settings.documents_path.mkdir(
            parents=True,
            exist_ok=True
        )

        # Cache
        self.redis = create_redis_client(self.settings.redis_url)

        self.db_engine = create_db_engine(self.settings.database_url)
        self.access_tokens = (AccessTokens(self.settings.jwt_secret, audience="chat")
                              if self.db_engine else None)

        # None = off. A TTL of 0 would mean "keep forever" in the cache itself.
        self.auth_cache = (
            create_cache(
                self.redis,
                namespace=AUTH_NAMESPACE,
                max_size=10_000,
                ttl_seconds=self.settings.auth_cache_ttl_seconds,
                dumps=dump_principal,
                loads=load_principal,
            )
            if self.settings.auth_cache_ttl_seconds > 0
            else None
        )

        self.embedder = CachedEmbedder(
            LocalEmbedder(
                self.settings.embedding_model,
                expected_dimension=(
                    self.settings.embedding_dimension
                ),
                batch_size=(
                    self.settings.embedding_batch_size
                ),
                num_threads=self.settings.embedding_threads,
            ),
            cache=create_cache(
                self.redis,
                namespace=EMBEDDING_NAMESPACE,
                max_size=self.settings.embedding_cache_size,
                ttl_seconds=self.settings.embedding_cache_ttl_seconds,
                dumps=dump_vector,
                loads=load_vector,
            ),
        )

        self.answer_cache = (
            create_cache(
                self.redis,
                namespace=ANSWER_NAMESPACE,
                max_size=self.settings.answer_cache_size,
                ttl_seconds=self.settings.answer_cache_ttl_seconds,
                dumps=dump_answer,
                loads=load_answer,
            )
            if self.settings.answer_cache_size > 0
            else None
        )

        self.store = ChromaStore(
            path=self.settings.chroma_path,
            collection_name=(
                self.settings.chroma_collection
            ),
            embedding_model=(
                self.settings.embedding_model
            ),
            embedding_dimension=(
                self.settings.embedding_dimension
            ),
        )

        self.reranker = CrossEncoderReranker(
            self.settings.reranker_model
        )

        self.retriever = HybridRetriever(
            store=self.store,
            embedder=self.embedder,
            reranker=self.reranker,
            dense_top_k=self.settings.dense_top_k,
            bm25_top_k=self.settings.bm25_top_k,
            rerank_candidates=(
                self.settings.rerank_candidates
            ),
            final_top_k=self.settings.final_top_k,
        )

        # Each process keeps the index in memory; this reloads it when another
        # process (the CLI, another worker) ingested. Keyed by collection, so
        # two indexes sharing one Redis don't reload each other.
        self.index_sync = IndexVersionSync(
            self.redis,
            retriever=self.retriever,
            store=self.store,
            key=f"rag:index_version:{self.settings.chroma_collection}",
        )

        self.ingestion = IngestionPipeline(
            settings=self.settings,
            loader=DocumentLoader(),
            embedder=self.embedder,
            store=self.store,
            retriever=self.retriever,
            index_sync=self.index_sync,
        )

        # Ingest runs as a job: the API submits it, one worker runs it.
        self.job_queue = create_job_queue(self.redis)
        self.ingest_worker = IngestWorker(self.job_queue, self.ingestion, self.index_sync)

        self.rate_limiter = RateLimiter(
            self.settings.rate_limit_per_minute,
            redis=self.redis,
        )

        # Per process on purpose: it protects THIS process's thread pool.
        self.chat_slots = ConcurrencyLimit(self.settings.max_concurrent_chats)

        self.agent = AgenticRAG(
            settings=self.settings,
            retriever=self.retriever,
            llm=(
                BedrockChatClient(self.settings)
                if self.settings.llm_provider == "bedrock"
                else OllamaChatClient(self.settings)
            ),
            answer_cache=self.answer_cache,
            # In Redis when there is one: any worker, or the API after a
            # restart, can continue the conversation.
            memory=(
                RedisSessionMemory(
                    self.redis,
                    max_messages=self.settings.max_history_messages,
                    ttl_seconds=self.settings.session_ttl_seconds,
                )
                if self.redis is not None
                else SessionMemory(self.settings.max_history_messages)
            ),
        )

        # off | pending | running | done | failed. /ready waits while pending or running.
        self.warmup_status = (
            "pending" if self.settings.warmup_on_startup else "off"
        )

    def warm_up(self) -> None:
        """
        Load every model now, so the first user request does not pay for it.

        A failed step is logged and skipped: the API still starts, and
        /ready reports what is wrong (for example, Ollama not running).
        """

        self.warmup_status = "running"

        warm_up_chunk = RetrievedChunk(
            chunk_id="warm-up", text="warm-up", source="warm-up", page=0, score=0.0
        )

        steps = {
            # Load the chat model and cache the system prompt in Ollama.
            "llm": self.agent.warm_up,
            # The inner embedder, not the cached one: a cache hit would skip loading the model.
            "embedder": lambda: self.embedder.embedder.embed(["warm-up"]),
            "reranker": lambda: self.reranker.rerank("warm-up", [warm_up_chunk]),
        }

        timings_ms: dict[str, float] = {}
        failed: list[str] = []

        for name, step in steps.items():
            started = time.perf_counter()

            try:
                step()
            except Exception:
                failed.append(name)
                logger.warning(
                    "Warm-up step failed",
                    exc_info=True,
                    extra=log_fields(step=name),
                )

            timings_ms[name] = round((time.perf_counter() - started) * 1000, 1)

        self.warmup_status = "failed" if failed else "done"

        logger.info(
            "Warm-up finished",
            extra=log_fields(
                status=self.warmup_status,
                failed_steps=failed,
                timings_ms=timings_ms,
            ),
        )
