from __future__ import annotations

import logging

from .agent import AgenticRAG
from .cache import (
    CachedEmbedder,
    create_cache,
    create_redis_client,
    dump_answer,
    dump_vector,
    load_answer,
    load_vector,
)
from .config import Settings
from .embeddings import LocalEmbedder
from .ingestion import IngestionPipeline
from .llm import OllamaChatClient
from .loaders import DocumentLoader
from .reranking import CrossEncoderReranker
from .retrieval import HybridRetriever
from .security import RateLimiter, parse_api_keys
from .store import ChromaStore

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

        self.embedder = CachedEmbedder(
            LocalEmbedder(
                self.settings.embedding_model,
                expected_dimension=(
                    self.settings.embedding_dimension
                ),
                batch_size=(
                    self.settings.embedding_batch_size
                ),
            ),
            cache=create_cache(
                self.redis,
                namespace="rag:embedding",
                max_size=self.settings.embedding_cache_size,
                ttl_seconds=self.settings.embedding_cache_ttl_seconds,
                dumps=dump_vector,
                loads=load_vector,
            ),
        )

        self.answer_cache = (
            create_cache(
                self.redis,
                namespace="rag:answer",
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

        self.ingestion = IngestionPipeline(
            settings=self.settings,
            loader=DocumentLoader(),
            embedder=self.embedder,
            store=self.store,
            retriever=self.retriever,
        )

        # Security: parsed once at startup, so a bad API_KEYS value fails fast.
        self.api_keys = parse_api_keys(self.settings.api_keys)

        if not self.api_keys:
            logger.warning(
                "API_KEYS is empty: authentication is DISABLED. "
                "Use this only for local development."
            )

        self.rate_limiter = RateLimiter(
            self.settings.rate_limit_per_minute,
            redis=self.redis,
        )

        self.agent = AgenticRAG(
            settings=self.settings,
            retriever=self.retriever,
            llm=OllamaChatClient(self.settings),
            answer_cache=self.answer_cache,
        )