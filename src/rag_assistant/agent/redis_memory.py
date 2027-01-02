"""Chat history in Redis: the API keeps no conversation state of its own, so
any API process, also after a restart, can continue any conversation.

Each session is one Redis list (like a capped table per session):
    rag:session:<client>:<session_id> -> [json message, json message, ...]
RPUSH adds the turn, LTRIM keeps the last KEPT_TURNS, EXPIRE removes a
session nobody used for SESSION_TTL_SECONDS. The three run in one MULTI/EXEC
transaction, so another worker never sees a half-written turn.

Fail open, like the caches: with Redis down a chat still works, just without
earlier messages, and a warning is logged. Showing old chats does fail.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Sequence
from dataclasses import asdict
from itertools import pairwise
from typing import Any, cast

from redis import Redis
from redis.client import Pipeline
from redis.exceptions import RedisError

from rag_assistant.models import CitedSource, Conversation, RetrievedChunk, Turn

logger = logging.getLogger(__name__)

NAMESPACE = "rag:session"

# For the user to read again. The LLM gets only the last `max_messages`.
KEPT_TURNS = 50


class RedisSessionMemory:

    def __init__(
        self,
        redis: Redis,
        max_messages: int = 10,
        ttl_seconds: int = 30 * 24 * 3600,
        namespace: str = NAMESPACE,
    ) -> None:

        self.redis = redis
        self.max_messages = max_messages
        self.ttl_seconds = ttl_seconds
        self.namespace = namespace

    def _key(self, session_id: str) -> str:
        return f"{self.namespace}:{session_id}"

    def get(self, session_id: str) -> list[dict[str, str]]:
        """What the LLM reads: the last messages, without their sources."""

        try:
            messages = self._read(session_id, first=-self.max_messages)
        except RedisError as exc:
            logger.warning("Redis read failed, chat history not loaded: %s", exc)
            return []

        return [
            {"role": message["role"], "content": message["content"]} for message in messages
        ]

    def turns(self, session_id: str) -> list[Turn]:
        """What the user reads: every kept turn. Raises RedisError when Redis is down."""

        return [
            Turn(
                question=question["content"],
                answer=answer["content"],
                sources=[CitedSource(**source) for source in answer.get("sources", [])],
            )
            for question, answer in pairwise(self._read(session_id, first=0))
            if (question["role"], answer["role"]) == ("user", "assistant")
        ]

    def _read(self, session_id: str, first: int) -> list[dict[str, Any]]:

        raw = cast("list[bytes]", self.redis.lrange(self._key(session_id), first, -1))
        messages: list[dict[str, Any]] = []

        for item in raw:
            try:
                messages.append(json.loads(item))
            except ValueError:
                logger.warning("Ignoring unreadable chat history entry")

        return messages

    def append_turn(
        self,
        session_id: str,
        user: str,
        assistant: str,
        sources: Sequence[RetrievedChunk] = (),
        only_existing: bool = False,
    ) -> None:

        key = self._key(session_id)
        cited = [
            asdict(CitedSource(item.chunk_id, item.source, item.page, item.score))
            for item in sources
        ]
        question = {"role": "user", "content": user}
        answer = {"role": "assistant", "content": assistant, "sources": cited}

        def write(pipe: Pipeline) -> None:
            deleted = only_existing and not pipe.exists(key)
            pipe.multi()

            if deleted:
                return

            pipe.rpush(
                key,
                json.dumps(question, ensure_ascii=False),
                json.dumps(answer, ensure_ascii=False),
            )
            pipe.ltrim(key, -max(2 * KEPT_TURNS, self.max_messages), -1)
            pipe.expire(key, self.ttl_seconds)

            client, separator, conversation_id = session_id.partition(":")
            if separator:
                index_key = self._index_key(client)
                now = time.time()
                pipe.zadd(index_key, {conversation_id: now})
                pipe.zremrangebyscore(index_key, 0, now - self.ttl_seconds)
                pipe.expire(index_key, self.ttl_seconds)

        try:
            # WATCH key, then MULTI ... EXEC: starts again when the key changes in between.
            self.redis.transaction(write, key)

        except RedisError as exc:
            logger.warning("Redis write failed, chat turn not saved: %s", exc)

    def delete(self, session_id: str) -> bool:
        """False when there is no such chat. Raises RedisError when Redis is down."""

        client, _, conversation_id = session_id.partition(":")

        pipe = self.redis.pipeline()
        pipe.delete(self._key(session_id))
        pipe.zrem(self._index_key(client), conversation_id)

        return pipe.execute()[0] > 0

    def _index_key(self, client: str) -> str:
        return f"{self.namespace}-index:{client}"

    def list_sessions(self, client: str, limit: int = 50) -> list[Conversation]:

        entries = cast(
            "list[tuple[bytes, float]]",
            self.redis.zrevrange(self._index_key(client), 0, limit - 1, withscores=True),
        )

        if not entries:
            return []

        pipe = self.redis.pipeline()
        for raw_id, _ in entries:
            pipe.lindex(self._key(f"{client}:{raw_id.decode()}"), -2)

        questions = cast("list[bytes | None]", pipe.execute())

        return [
            Conversation(
                session_id=raw_id.decode(),
                last_question=json.loads(question)["content"],
                updated_at=updated_at,
            )
            for (raw_id, updated_at), question in zip(entries, questions, strict=True)
            if question is not None
        ]