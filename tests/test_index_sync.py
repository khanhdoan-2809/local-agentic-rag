"""Module 6: reload the in-memory index when another process changed it.

Unit tests: a dict stands in for Redis and a fake for the index. The real
thing (two processes, one Chroma folder, a real Redis) is tested in
test_redis_integration.py.
"""

from __future__ import annotations

import threading
import time
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from redis import Redis

from rag_assistant import api
from rag_assistant.retrieval import IndexVersionSync

KEY = "rag:index_version:test"


class DictRedis:
    """Just GET and SET, like Redis: values come back as bytes."""

    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}

    def get(self, key: str) -> bytes | None:
        return self.data.get(key)

    def set(self, key: str, value: str) -> None:
        self.data[key] = value.encode()


class Disk:
    """The index files, which another process can change."""

    def __init__(self, version: str = "v1") -> None:
        self.version = version


class FakeIndex:
    """Store + retriever in one: a reload copies the disk version into memory."""

    def __init__(self, disk: Disk, reopen_seconds: float = 0.0) -> None:
        self.disk = disk
        self.index_version = disk.version
        self.reopen_seconds = reopen_seconds
        self.reopens = 0
        self.fail_next_reopen = False

    def reopen(self) -> None:
        if self.fail_next_reopen:
            self.fail_next_reopen = False
            raise OSError("index files locked")
        time.sleep(self.reopen_seconds)
        self.reopens += 1

    def refresh(self) -> None:
        self.index_version = self.disk.version


def make_sync(redis: object, index: FakeIndex) -> IndexVersionSync:
    return IndexVersionSync(cast(Any, redis), retriever=index, store=index, key=KEY)


@pytest.fixture
def redis() -> DictRedis:
    return DictRedis()


def another_process_ingests(disk: Disk, redis: DictRedis, version: str) -> None:
    disk.version = version
    redis.set(KEY, version)


def test_nothing_published_means_nothing_to_reload(redis):
    index = FakeIndex(Disk())

    assert make_sync(redis, index).ensure_fresh() is False
    assert index.reopens == 0


def test_a_version_published_by_another_process_is_loaded_once(redis):
    disk = Disk()
    index = FakeIndex(disk)
    sync = make_sync(redis, index)

    another_process_ingests(disk, redis, "v2")

    assert sync.ensure_fresh() is True
    assert index.index_version == "v2"
    assert sync.ensure_fresh() is False  # already current: one GET, no reload
    assert index.reopens == 1


def test_the_publisher_does_not_reload_its_own_change(redis):
    disk = Disk()
    index = FakeIndex(disk)
    sync = make_sync(redis, index)

    disk.version = "v2"  # this process ingests...
    index.refresh()
    sync.publish()  # ...and tells the others

    assert redis.get(KEY) == b"v2"
    assert sync.ensure_fresh() is False
    assert index.reopens == 0


def test_a_version_the_disk_never_reaches_reloads_once_not_on_every_chat(redis):
    # Redis kept the version of an index that was deleted since.
    index = FakeIndex(Disk("v1"))
    sync = make_sync(redis, index)
    redis.set(KEY, "ghost")

    results = [sync.ensure_fresh() for _ in range(5)]

    assert results == [True, False, False, False, False]
    assert index.reopens == 1


def test_many_chats_arriving_together_reload_only_once(redis):
    disk = Disk()
    index = FakeIndex(disk, reopen_seconds=0.2)
    sync = make_sync(redis, index)
    another_process_ingests(disk, redis, "v2")

    start = threading.Barrier(8)
    results: list[bool] = []

    def chat() -> None:
        start.wait()
        results.append(sync.ensure_fresh())

    threads = [threading.Thread(target=chat) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    assert results.count(True) == 1
    assert index.reopens == 1
    assert index.index_version == "v2"


def test_a_failed_reload_keeps_the_old_index_and_tries_again_next_chat(redis):
    disk = Disk()
    index = FakeIndex(disk)
    sync = make_sync(redis, index)
    another_process_ingests(disk, redis, "v2")

    index.fail_next_reopen = True
    assert sync.ensure_fresh() is False
    assert index.index_version == "v1"  # still answering, from the old index

    assert sync.ensure_fresh() is True
    assert index.index_version == "v2"


def test_without_redis_there_is_nothing_to_sync():
    index = FakeIndex(Disk())
    sync = make_sync(None, index)

    sync.publish()
    assert sync.ensure_fresh() is False


def test_redis_down_keeps_the_current_index():
    index = FakeIndex(Disk())
    down = Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.2)
    sync = make_sync(down, index)

    sync.publish()  # logs a warning, does not raise
    assert sync.ensure_fresh() is False
    assert index.index_version == "v1"


# ---------- wiring ----------


def test_an_ingest_publishes_the_new_version(app, documents, redis):
    app.index_sync.redis = redis

    app.ingestion.ingest()

    assert redis.get(app.index_sync.key) == app.retriever.index_version.encode()


def test_every_chat_checks_for_a_newer_index_first(monkeypatch, indexed_app):
    checks: list[bool] = []
    monkeypatch.setattr(indexed_app.index_sync, "ensure_fresh", lambda: checks.append(True))
    monkeypatch.setattr(api.dependencies, "get_application", lambda: indexed_app)

    response = TestClient(api.app).post("/api/v1/chat", json={"message": "hello"})

    assert response.status_code == 200
    assert checks == [True]
