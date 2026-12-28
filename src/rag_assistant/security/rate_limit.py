"""
Fixed window: one counter per client per clock minute.
If Redis fails, requests are ALLOWED (fail open): a broken limiter must
never take chat down. A WARNING is logged once per outage.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

from redis import Redis
from redis.exceptions import RedisError

from rag_shared.observability import log_fields

logger = logging.getLogger(__name__)

WINDOW_SECONDS = 60
KEY_PREFIX = "rag:ratelimit"


@dataclass(frozen=True, slots=True)
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    retry_after: int  # seconds until the current window ends


class RateLimiter:

    def __init__(self, limit_per_minute: int, redis: Redis) -> None:
        self.limit = limit_per_minute
        self.redis = redis
        self._redis_ok = True

    @property
    def enabled(self) -> bool:
        return self.limit > 0

    def check(self, client: str) -> RateLimitResult:
        if not self.enabled:
            return RateLimitResult(allowed=True, limit=0, remaining=0, retry_after=0)

        now = time.time()
        window = int(now // WINDOW_SECONDS)
        retry_after = max(1, WINDOW_SECONDS - int(now % WINDOW_SECONDS))

        count = self._increment(client, window)

        if count is None:
            # Redis is down: fail open.
            return RateLimitResult(
                allowed=True, limit=self.limit, remaining=self.limit, retry_after=0
            )

        return RateLimitResult(
            allowed=count <= self.limit,
            limit=self.limit,
            remaining=max(0, self.limit - count),
            retry_after=retry_after,
        )

    def _increment(self, client: str, window: int) -> int | None:

        key = f"{KEY_PREFIX}:{client}:{window}"

        try:
            # One MULTI/EXEC transaction: the key can never be left without a TTL.
            pipe = self.redis.pipeline()
            pipe.incr(key)
            pipe.expire(key, WINDOW_SECONDS)
            count, _ = pipe.execute()

        except RedisError as exc:
            if self._redis_ok:
                self._redis_ok = False
                logger.warning(
                    "Rate limiter cannot reach Redis: allowing all requests",
                    extra=log_fields(error_type=type(exc).__name__),
                )
            return None

        if not self._redis_ok:
            self._redis_ok = True
            logger.info("Rate limiter reconnected to Redis")

        return int(count)