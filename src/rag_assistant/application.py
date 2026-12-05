from __future__ import annotations

from .agent import AgenticRAG
from .config import Settings
from .embeddings import LocalEmbedder
from .ingestion import IngestionPipeline
from .llm import OllamaChatClient
from .loaders import DocumentLoader
from .reranking import CrossEncoderReranker
from .retrieval import HybridRetriever
from .store import ChromaStore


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

        self.embedder = LocalEmbedder(
            self.settings.embedding_model,
            expected_dimension=(
                self.settings.embedding_dimension
            ),
            batch_size=(
                self.settings.embedding_batch_size
            ),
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

        self.agent = AgenticRAG(
            settings=self.settings,
            retriever=self.retriever,
            llm=OllamaChatClient(self.settings),
        )