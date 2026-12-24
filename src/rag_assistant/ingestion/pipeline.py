from __future__ import annotations

import logging
from pathlib import Path

from ..config import Settings
from ..interfaces import Embedder
from ..retrieval import ChromaStore, HybridRetriever, IndexVersionSync
from .articles import chunk_by_article
from .chunking import chunk_documents
from .loaders import SUPPORTED_EXTENSIONS, DocumentLoader
from .normalize import normalize_documents

logger = logging.getLogger(__name__)

# CHUNK_BY -> how to split a file.
CHUNKERS = {
    "words": chunk_documents,
    "article": chunk_by_article,
}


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
        embedder: Embedder,
        store: ChromaStore,
        retriever: HybridRetriever,
        index_sync: IndexVersionSync | None = None,
    ) -> None:

        self.settings = settings
        self.loader = loader
        self.embedder = embedder
        self.store = store
        self.retriever = retriever

        # Tells other processes (API workers, the CLI) that the index changed.
        # Without one: a sync with no Redis, which does nothing (a "null
        # object"), so ingest() needs no `if` for it.
        self.index_sync = index_sync or IndexVersionSync(
            None, retriever=retriever, store=store
        )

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
            "skipped": 0,
            "unchanged": 0,
        }

        current_sources = {
            path.resolve().relative_to(root).as_posix()
            for path in files
        }

        # source -> chunk IDs already in the index.
        indexed_ids: dict[str, set[str]] = {}

        for item in self.store.get_all():

            source = item.get("metadata", {}).get("source")

            if source:
                indexed_ids.setdefault(str(source), set()).add(item["id"])

        existing_sources = set(indexed_ids)

        for path in files:

            source = (
                path.resolve()
                .relative_to(root)
                .as_posix()
            )

            documents = normalize_documents(
                self.loader.load(
                    path,
                    root
                )
            )

            chunks = CHUNKERS[self.settings.chunk_by](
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

            # Chunk IDs hash source, page, position and text, so the same
            # IDs mean the same chunks: skip the expensive embedding step.
            # (A different embedding model is blocked by ChromaStore.)
            if {chunk.chunk_id for chunk in chunks} == indexed_ids.get(source):

                summary["unchanged"] += 1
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

        self.index_sync.publish()

        return summary