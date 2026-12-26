"""Chat history in Redis: the API keeps no conversation state of its own.

SessionMemory keeps history in a dict inside the process. That breaks as
soon as there is more than one process, or the process restarts:
- 2 workers: question 1 lands on worker A, the follow-up on worker B, which
  has never seen the conversation ("it" in the follow-up means nothing);
- a restart or a deploy forgets every conversation;
- the dict only grows: sessions are never removed.

Here each session is one Redis list (like a capped table per session):
    rag:session:<client>:<session_id> -> [json message, json message, ...]
RPUSH adds the turn, LTRIM keeps the last N messages, EXPIRE removes a
session nobody used for SESSION_TTL_SECONDS. The three run in one MULTI/EXEC
transaction, so another worker never sees a half-written turn.

Fail open, like the caches: with Redis down a chat still works, just without
earlier messages, and a warning is logged.
"""

from __future__ import annotations

import json
import logging
import time
from typing import cast

from redis import Redis
from redis.exceptions import RedisError

from rag_assistant.models import Conversation

logger = logging.getLogger(__name__)

NAMESPACE = "rag:session"


class RedisSessionMemory:

    def __init__(
        self,
        redis: Redis,
        max_messages: int = 10,
        ttl_seconds: int = 24 * 3600,
        namespace: str = NAMESPACE,
    ) -> None:

        self.redis = redis
        self.max_messages = max_messages
        self.ttl_seconds = ttl_seconds
        self.namespace = namespace

    def _key(self, session_id: str) -> str:
        return f"{self.namespace}:{session_id}"

    def get(self, session_id: str) -> list[dict[str, str]]:

        try:
            raw = cast("list[bytes]", self.redis.lrange(self._key(session_id), 0, -1))
        except RedisError as exc:
            logger.warning("Redis read failed, chat history not loaded: %s", exc)
            return []

        messages: list[dict[str, str]] = []

        for item in raw:
            try:
                messages.append(json.loads(item))
            except ValueError:
                logger.warning("Ignoring unreadable chat history entry")

        return messages

    def append_turn(self, session_id: str, user: str, assistant: str) -> None:

        key = self._key(session_id)

        try:
            # transaction=True (the default): MULTI ... EXEC, all or nothing.
            pipe = self.redis.pipeline()
            pipe.rpush(
                key,
                json.dumps({"role": "user", "content": user}, ensure_ascii=False),
                json.dumps({"role": "assistant", "content": assistant}, ensure_ascii=False),
            )
            pipe.ltrim(key, -self.max_messages, -1)
            pipe.expire(key, self.ttl_seconds)

            client, separator, conversation_id = session_id.partition(":")
            if separator:
                index_key = self._index_key(client)
                now = time.time()
                pipe.zadd(index_key, {conversation_id: now})
                pipe.zremrangebyscore(index_key, 0, now - self.ttl_seconds)
                pipe.expire(index_key, self.ttl_seconds)

            pipe.execute()

        except RedisError as exc:
            logger.warning("Redis write failed, chat turn not saved: %s", exc)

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