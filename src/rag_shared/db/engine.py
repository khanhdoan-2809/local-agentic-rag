from __future__ import annotations

import logging

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from ..observability import log_fields

logger = logging.getLogger(__name__)


def create_db_engine(database_url: str) -> Engine | None:
    """None when DATABASE_URL is empty: the app then runs without user accounts."""

    if not database_url:
        return None

    return create_engine(
        database_url,
        pool_size=5,
        max_overflow=5,
        # Seconds. A request fails fast instead of queueing behind a dead database.
        pool_timeout=5,
        connect_args={"connect_timeout": 3},
        pool_pre_ping=True,
        # Keeps emails and password hashes out of error messages and logs.
        hide_parameters=True,
    )


def database_is_up(engine: Engine) -> bool:
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        logger.warning("Database check failed", extra=log_fields(error=str(exc)))
        return False

    return True
