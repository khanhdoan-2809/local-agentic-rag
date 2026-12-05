from __future__ import annotations

import logging
from pathlib import Path

from .chunking import chunk_documents
from .config import Settings
from .embeddings import LocalEmbedder
from .loaders import SUPPORTED_EXTENSIONS, DocumentLoader
from .retrieval import HybridRetriever
from .store import ChromaStore

logger = logging.getLogger(__name__)


def _in_scope(source: str, scope: str | None) -> bool:
    """
    True when an indexed source lives inside the ingested folder.

    scope=None means the whole documents folder was ingested.
    """

    if scope is None:
        return True

    return source == scope or source.startswith(scope + "/")


class IngestionPipeline:

    def __init__(
        self,
        settings: Settings,
        loader: DocumentLoader,
        embedder: LocalEmbedder,
        store: ChromaStore,
        retriever: HybridRetriever,
    ) -> None:

        self.settings = settings
        self.loader = loader
        self.embedder = embedder
        self.store = store
        self.retriever = retriever

    def ingest(
        self,
        target: Path | None = None
    ) -> dict[str, int]:

        root = self.settings.documents_path.resolve()

        root.mkdir(
            parents=True,
            exist_ok=True
        )

        target = (target or root).resolve()

        if target != root and root not in target.parents:

            raise ValueError(
                f"Path must be inside the documents directory: {root}"
            )

        if not target.exists():
            raise FileNotFoundError(target)

        if target.is_file():

            files = [target]

        else:

            files = sorted(
                path
                for path in target.rglob("*")
                if (
                    path.is_file()
                    and path.suffix.lower() in SUPPORTED_EXTENSIONS
                )
            )

        summary = {
            "files": 0,
            "chunks": 0,
            "skipped": 0
        }

        current_sources = {
            path.resolve().relative_to(root).as_posix()
            for path in files
        }

        existing_sources = {
            str(item["metadata"].get("source", ""))
            for item in self.store.get_all()
            if item.get("metadata", {}).get("source")
        }

        for path in files:

            source = (
                path.resolve()
                .relative_to(root)
                .as_posix()
            )

            documents = self.loader.load(
                path,
                root
            )

            chunks = chunk_documents(
                documents,
                chunk_words=self.settings.chunk_words,
                overlap_words=self.settings.chunk_overlap_words,
            )

            if not chunks:

                logger.warning(
                    "Removing empty or unsupported document from index: %s",
                    source
                )

                self.store.delete_source(source)

                summary["skipped"] += 1
                continue

            # Embed all chunks in batches.
            vectors = self.embedder.embed(
                [
                    chunk.text
                    for chunk in chunks
                ]
            )

            # Replace the old document only after extraction
            # and embedding have completed successfully.
            self.store.replace_source(
                source,
                chunks,
                vectors
            )

            summary["files"] += 1
            summary["chunks"] += len(chunks)

            logger.info(
                "Indexed %s into %s chunks",
                source,
                len(chunks)
            )

        # Remove stale entries for deleted or renamed files.
        if target.is_dir():

            scope = (
                None
                if target == root
                else target.relative_to(root).as_posix().rstrip("/")
            )

            for stale_source in existing_sources:

                if (
                    _in_scope(stale_source, scope)
                    and stale_source not in current_sources
                ):

                    self.store.delete_source(
                        stale_source
                    )

                    logger.info(
                        "Removed stale indexed source: %s",
                        stale_source
                    )

        self.retriever.refresh()

        return summary