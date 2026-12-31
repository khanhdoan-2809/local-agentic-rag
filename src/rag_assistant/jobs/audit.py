from __future__ import annotations

from sqlalchemy import Engine

from rag_shared.db.audit import Actor, AuditAction, record


class IngestAudit:
    """
    Writes down who asked for an ingest. Call it BEFORE queueing the job.

    The queue is in Redis, so the two can't share a transaction: the row means
    "requested", not "done".
    """

    def __init__(self, engine: Engine | None) -> None:
        self._engine = engine

    def record(self, actor: Actor, relative_path: str) -> None:
        # Without a database nobody can log in, so nobody gets here.
        assert self._engine is not None

        with self._engine.begin() as connection:
            record(
                connection,
                actor,
                AuditAction.CORPUS_INGEST_REQUESTED,
                "corpus",
                relative_path,
                {},
            )
