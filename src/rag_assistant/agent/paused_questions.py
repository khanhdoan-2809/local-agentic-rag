"""Questions that wait for the user's reply.

While a question runs, LangGraph keeps its checkpoint in memory. Only a question
that pauses is copied to PostgreSQL, so any API process can continue it, also
after a restart, and an answered question leaves nothing behind.
"""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from importlib.metadata import version
from itertools import groupby
from operator import itemgetter
from typing import TYPE_CHECKING, Any

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from sqlalchemy import ColumnElement, Engine, delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from rag_shared.db import PausedQuestion
from rag_shared.observability import log_fields

from ..models import Activity, RetrievedChunk

if TYPE_CHECKING:
    from langchain_core.runnables import RunnableConfig

logger = logging.getLogger(__name__)

# Raise it when a node or the state of the graph changes: a question paused by
# another release is dropped, not continued in the wrong place.
GRAPH_VERSION = 1
STATE_VERSION = "/".join(
    [str(GRAPH_VERSION), version("langgraph"), version("langgraph-checkpoint")]
)

# Every run has its own checkpointer, so one name is enough.
THREAD_ID = "question"
THREAD: RunnableConfig = {"configurable": {"thread_id": THREAD_ID}}

# Of our own classes, a saved state may only build these.
_SERDE = JsonPlusSerializer(allowed_msgpack_modules=[Activity, RetrievedChunk])


def new_checkpointer() -> InMemorySaver:
    """For one run of the graph."""

    return InMemorySaver(serde=_SERDE)


def restore_checkpointer(state: bytes) -> InMemorySaver | None:
    """As dump_checkpoint() saved it. None when the state can't be read."""

    checkpointer = new_checkpointer()

    try:
        checkpoint, metadata, writes = _SERDE.loads_typed(("msgpack", state))
        config = checkpointer.put(
            {"configurable": {"thread_id": THREAD_ID, "checkpoint_ns": ""}},
            checkpoint,
            metadata,
            checkpoint["channel_versions"],
        )
        for task_id, group in groupby(writes, key=itemgetter(0)):
            checkpointer.put_writes(
                config, [(channel, value) for _, channel, value in group], task_id
            )
    except Exception as exc:  # bad bytes fail in many ways, and must not block the chat
        _warn("Paused question not readable", exc)
        return None

    return checkpointer


def dump_checkpoint(checkpointer: InMemorySaver) -> bytes:

    saved = checkpointer.get_tuple(THREAD)

    if saved is None:
        raise RuntimeError("The graph has not run with this checkpointer")

    return _SERDE.dumps_typed((saved.checkpoint, saved.metadata, saved.pending_writes))[1]


class PausedQuestions:
    """At most one per chat, kept as long as an unused chat history."""

    def __init__(self, engine: Engine, ttl_seconds: int) -> None:

        self._engine = engine
        self._ttl = timedelta(seconds=ttl_seconds)

    def load(self, session_id: str) -> bytes | None:
        """None when nothing waits. Also when the database fails: then it is a new question."""

        try:
            with self._engine.connect() as connection:
                return connection.scalar(
                    select(PausedQuestion.state).where(
                        *_is_chat(session_id),
                        PausedQuestion.version == STATE_VERSION,
                        PausedQuestion.expires_at > func.now(),
                    )
                )
        except SQLAlchemyError as exc:
            _warn("Paused question not loaded", exc)
            return None

    def save(self, session_id: str, state: bytes) -> None:
        """Fails when the database does: the reply would have nothing to continue."""

        values: dict[str, Any] = {
            "version": STATE_VERSION,
            "state": state,
            "expires_at": func.now() + self._ttl,
        }

        with self._engine.begin() as connection:
            connection.execute(
                delete(PausedQuestion).where(PausedQuestion.expires_at <= func.now())
            )
            connection.execute(
                insert(PausedQuestion)
                .values(**_key(session_id), **values)
                .on_conflict_do_update(constraint="pk_paused_questions", set_=values)
            )

    def delete(self, session_id: str, state: bytes) -> None:
        """Only this pause, not a newer one. Never fails the chat: its answer is ready."""

        try:
            with self._engine.begin() as connection:
                connection.execute(
                    delete(PausedQuestion).where(
                        *_is_chat(session_id), PausedQuestion.state == state
                    )
                )
        except SQLAlchemyError as exc:
            _warn("Paused question not deleted", exc)

    def discard(self, session_id: str) -> bool:
        """Fails when the database does: the user must not think that it is gone."""

        with self._engine.begin() as connection:
            result = connection.execute(delete(PausedQuestion).where(*_is_chat(session_id)))

        return result.rowcount > 0


def _key(session_id: str) -> dict[str, Any]:
    """The API names a session "<user ID>:<chat ID>"."""

    user_id, _, chat_id = session_id.partition(":")

    return {"user_id": uuid.UUID(user_id), "chat_id": chat_id}


def _is_chat(session_id: str) -> list[ColumnElement[bool]]:

    return [getattr(PausedQuestion, name) == value for name, value in _key(session_id).items()]


def _warn(message: str, exc: Exception) -> None:

    logger.warning(message, extra=log_fields(error_type=type(exc).__name__))
