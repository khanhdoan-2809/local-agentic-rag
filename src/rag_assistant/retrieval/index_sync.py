"""Keep this process's in-memory index in step with the index on disk.

Every process that searches (the API, a CLI run, each worker if there are
several) builds its own in-memory copies when it starts:
- HybridRetriever's snapshot: the chunk records and the BM25 index;
- Chroma's vector index (embedded Chroma loads it into the process).

When ANOTHER process ingests, the files on disk change but these copies do
not. Example: `rag ingest` from the CLI while the API runs. The API keeps
answering from the old index: BM25 misses the new chunks, dense search
misses them too, and the answer cache keeps the old index version.

The fix is a version number in Redis, used like an ETag or a cache
invalidation key: whoever changes the index publishes its new version;
every process compares that with its own before each chat (one GET, well
under a millisecond) and reloads only when they differ.
"""

from __future__ import annotations

import logging
import threading
from typing import Protocol, cast

from redis import Redis
from redis.exceptions import RedisError

from ..observability import log_fields

logger = logging.getLogger(__name__)

KEY_PREFIX = "rag:index_version"


class _Store(Protocol):
    def reopen(self) -> None: ...


class _Retriever(Protocol):
    @property
    def index_version(self) -> str: ...

    def refresh(self) -> None: ...


class IndexVersionSync:

    def __init__(
        self,
        redis: Redis | None,
        retriever: _Retriever,
        store: _Store,
        key: str = KEY_PREFIX,
    ) -> None:
        """redis None = one process only: nothing to sync, every call is a no-op."""

        self.redis = redis
        self.retriever = retriever
        self.store = store
        self.key = key

        # The last published version this process already handled (reloaded
        # for, or published itself). Each new version causes at most ONE
        # reload, even if the disk never matches it: say Redis still holds
        # the version of an index that was deleted since.
        self._handled: str | None = None
        self._lock = threading.Lock()

    def publish(self) -> None:
        """Tell the other processes the index changed. Call after ingest."""

        if self.redis is None:
            return

        version = self.retriever.index_version

        try:
            self.redis.set(self.key, version)
        except RedisError as exc:
            logger.warning(
                "Redis write failed, other processes keep the old index: %s", exc
            )
            return

        self._handled = version

    def ensure_fresh(self) -> bool:
        """Reload the index if another process published a different one.

        Returns True when it reloaded. Never raises: when Redis or the reload
        fails, this process keeps searching the index it has.
        """

        published = self._published()

        if (
            published is None
            or published == self._handled
            or published == self.retriever.index_version
        ):
            return False

        # One thread reloads; others arriving meanwhile wait, then see the
        # new _handled and return (check, lock, check again).
        with self._lock:
            if published == self._handled:
                return False

            old_version = self.retriever.index_version

            try:
                self.store.reopen()
                self.retriever.refresh()
            except Exception:
                logger.exception("Index reload failed, still searching the old index")
                return False

            self._handled = published

        logger.info(
            "Index reloaded: another process changed it",
            extra=log_fields(
                old_version=old_version,
                published_version=published,
                loaded_version=self.retriever.index_version,
            ),
        )
        return True

    def _published(self) -> str | None:

        if self.redis is None:
            return None

        try:
            value = cast("bytes | None", self.redis.get(self.key))
        except RedisError as exc:
            logger.warning("Redis read failed, index version not checked: %s", exc)
            return None

        return value.decode() if value is not None else None
