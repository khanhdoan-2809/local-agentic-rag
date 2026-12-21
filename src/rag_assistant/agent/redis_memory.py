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
from typing import cast

from redis import Redis
from redis.exceptions import RedisError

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
            pipe.execute()

        except RedisError as exc:
            logger.warning("Redis write failed, chat turn not saved: %s", exc)
