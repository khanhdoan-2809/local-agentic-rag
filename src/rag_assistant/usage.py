"""How much each user uses chat: one usage_events row per chat request, never its text."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import Engine, insert
from sqlalchemy.exc import SQLAlchemyError

from rag_shared.db import UsageEvent
from rag_shared.observability import log_fields

logger = logging.getLogger(__name__)

Outcome = Literal["ok", "timeout", "rejected", "error"]


@dataclass
class LLMUsage:
    """The LLM calls of one chat, added up."""

    calls: int = 0
    # None when there were calls and none of them reported its tokens.
    input_tokens: int | None = 0
    output_tokens: int | None = 0

    def start_call(self) -> None:
        self.calls += 1

        if self.calls == 1:
            self.input_tokens = self.output_tokens = None

    def add_tokens(self, reported: Any) -> None:
        """`usage` of an OpenAI-style response: Ollama's, or the one from_converse() makes."""

        if reported is not None:
            self.input_tokens = (self.input_tokens or 0) + reported.prompt_tokens
            self.output_tokens = (self.output_tokens or 0) + reported.completion_tokens


_current: ContextVar[LLMUsage | None] = ContextVar("llm_usage", default=None)


@contextmanager
def count_into(usage: LLMUsage) -> Iterator[None]:
    """Adds up the LLM calls made inside the block."""

    token = _current.set(usage)

    try:
        yield
    finally:
        _current.reset(token)


def current_usage() -> LLMUsage:
    """The one of this chat. Outside a chat (evaluation, tests): one that nobody reads."""

    return _current.get() or LLMUsage()


class UsageLog:
    def __init__(self, engine: Engine | None) -> None:
        self._engine = engine

    def record(
        self,
        user_id: uuid.UUID,
        model: str,
        outcome: Outcome,
        usage: LLMUsage,
        cache_hit: bool = False,
    ) -> None:
        """Never fails the chat: a lost row is only a gap in the statistics."""

        if self._engine is None:
            return

        try:
            with self._engine.begin() as connection:
                connection.execute(
                    insert(UsageEvent).values(
                        user_id=user_id,
                        model=model,
                        outcome=outcome,
                        cache_hit=cache_hit,
                        llm_calls=usage.calls,
                        input_tokens=usage.input_tokens,
                        output_tokens=usage.output_tokens,
                    )
                )
        except SQLAlchemyError as exc:
            logger.warning("Usage not recorded", extra=log_fields(error_type=type(exc).__name__))
