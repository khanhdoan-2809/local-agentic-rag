"""A circuit breaker for Redis: while it is down, commands fail at once."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from redis import Connection, ConnectionPool
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

logger = logging.getLogger(__name__)


class FailFastPool(ConnectionPool):
    """The Redis timeouts don't cover the name lookup. With the container
    stopped, that alone takes 8 s, for every command.

    So the first failed connect closes this pool. A background thread, not the
    next request, tries every retry_seconds and opens it when Redis answers.
    """

    def __init__(self, *args: Any, retry_seconds: float = 1.0, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.retry_seconds = retry_seconds
        self._down = False
        self._down_lock = threading.Lock()

    def get_connection(self, *args: Any, **kwargs: Any) -> Connection:
        if self._down:
            raise RedisConnectionError("Redis is down, not tried")

        try:
            return super().get_connection(*args, **kwargs)
        except (RedisConnectionError, RedisTimeoutError):
            self._mark_down()
            raise

    def _mark_down(self) -> None:
        with self._down_lock:
            if self._down:
                return
            self._down = True

        logger.warning("Redis is down: skipping it until it answers")
        threading.Thread(target=self._wait_for_redis, name="redis-reconnect", daemon=True).start()

    def _wait_for_redis(self) -> None:
        while True:
            time.sleep(self.retry_seconds)
            connection = self.connection_class(**self.connection_kwargs)

            try:
                connection.connect()
            except Exception:  # any error: if this thread ended, Redis would stay skipped
                continue
            finally:
                connection.disconnect()

            self._down = False
            logger.info("Redis answers again")
            return
