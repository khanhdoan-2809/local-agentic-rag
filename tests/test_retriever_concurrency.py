"""Module 4: searching while the in-memory index is being refreshed.

FastAPI runs sync endpoints in a thread pool, so an ingest (which ends with
retriever.refresh()) and a chat (which calls retriever.search()) can run at
the same time, in different threads.

These tests pause a refresh at a chosen point and check what other threads
see meanwhile. Events decide the order, not sleeps or luck, so a race that
would show up once in a thousand runs in production shows up every time here.
"""

from __future__ import annotations

import threading
from typing import Any

import numpy as np
import pytest
from fakes import FakeEmbedder, FakeReranker

from rag_assistant.retrieval import HybridRetriever
from rag_assistant.retrieval import hybrid as hybrid_module

V1 = {
    "loan": "loan to value is eighty percent",
    "timeout": "every call needs a timeout and a retry with backoff",
    "logging": "never log passwords or tokens",
}
V2 = {"loan-v2": "loan to value is ninety percent"}
V3 = {"audit": "keep the audit trail for five years"}


class MemoryStore:
    """A store with no vectors: dense search finds nothing, so every result
    comes from BM25 alone and the expected answer is exact."""

    def __init__(self, texts: dict[str, str]) -> None:
        self.records: list[dict[str, Any]] = []
        self.replace(texts)

    def replace(self, texts: dict[str, str]) -> None:
        """Like an ingest that already wrote to the database."""
        self.records = [
            {"id": chunk_id, "text": text, "metadata": {"source": f"{chunk_id}.md"}}
            for chunk_id, text in texts.items()
        ]

    def get_all(self) -> list[dict[str, Any]]:
        return [dict(record) for record in self.records]

    def dense_search(self, vector: np.ndarray, top_k: int) -> list[dict[str, Any]]:
        return []


class PausedBM25Build:
    """Makes the NEXT BM25 build stop halfway through a refresh until released.

    That is the moment the old refresh() had replaced the records but not yet
    the BM25 index built from them.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.started = threading.Event()
        self.release = threading.Event()
        self._armed = True

        gate = self
        real_bm25 = hybrid_module.BM25Index

        class Paused(real_bm25):
            def __init__(self, documents, *args, **kwargs):
                if gate._armed:
                    gate._armed = False
                    gate.started.set()
                    if not gate.release.wait(timeout=10):
                        raise TimeoutError("test never released the BM25 build")
                super().__init__(documents, *args, **kwargs)

        monkeypatch.setattr(hybrid_module, "BM25Index", Paused)


def make_retriever(store: MemoryStore) -> HybridRetriever:
    return HybridRetriever(
        store=store,
        embedder=FakeEmbedder(),
        reranker=FakeReranker(),
        final_top_k=3,
    )


def found(retriever: HybridRetriever, query: str) -> list[str]:
    return [chunk.chunk_id for chunk in retriever.search(query)]


def test_a_search_during_a_refresh_sees_the_old_index_whole(monkeypatch):
    store = MemoryStore(V1)
    retriever = make_retriever(store)
    paused = PausedBM25Build(monkeypatch)
    store.replace(V2)

    refresher = threading.Thread(target=retriever.refresh)
    refresher.start()
    assert paused.started.wait(timeout=5)

    try:
        # Halfway through the refresh. The old code mixed the NEW records
        # with the OLD BM25 index here: BM25 hit #1 ("timeout") was looked up
        # in a 1-record list -> IndexError (or, with more records, the wrong chunk).
        during = found(retriever, "timeout retry backoff")
    finally:
        paused.release.set()
        refresher.join(timeout=5)

    assert during == ["timeout"]  # the old index, all of it
    assert found(retriever, "timeout retry backoff") == []  # then the new one
    assert found(retriever, "ninety percent") == ["loan-v2"]


def test_when_two_refreshes_overlap_the_newest_data_wins(monkeypatch):
    store = MemoryStore(V1)
    retriever = make_retriever(store)
    paused = PausedBM25Build(monkeypatch)

    store.replace(V2)
    first = threading.Thread(target=retriever.refresh)  # reads V2, then pauses
    first.start()
    assert paused.started.wait(timeout=5)

    store.replace(V3)  # a second ingest lands
    second = threading.Thread(target=retriever.refresh)
    second.start()
    # Without a lock the second refresh finishes now, before the first...
    second.join(timeout=0.5)

    paused.release.set()  # ...and then the first, older one finishes LAST.
    first.join(timeout=5)
    second.join(timeout=5)

    assert found(retriever, "audit trail years") == ["audit"]
    assert retriever.chunk_count == 1
    assert retriever.index_version == make_retriever(MemoryStore(V3)).index_version
