"""How much chat is used, per day. The chat API writes the rows."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import Date, Engine, cast, func, select

from rag_shared.db import UsageEvent

_NUMBERS = {
    "chats": func.count(),
    "failed_chats": func.count().filter(UsageEvent.outcome != "ok"),
    "cache_hits": func.count().filter(UsageEvent.cache_hit),
    "llm_calls": func.coalesce(func.sum(UsageEvent.llm_calls), 0),
    "input_tokens": func.coalesce(func.sum(UsageEvent.input_tokens), 0),
    "output_tokens": func.coalesce(func.sum(UsageEvent.output_tokens), 0),
    # The token counts above miss these.
    "chats_without_token_count": func.count().filter(UsageEvent.input_tokens.is_(None)),
}


def daily_usage(
    engine: Engine, first: date, last: date, user_id: uuid.UUID | None = None
) -> dict[str, Any]:
    """Every day from first to last, both included, in UTC. Quiet days are zeros."""

    day = cast(func.timezone("UTC", UsageEvent.created_at), Date).label("day")
    query = (
        select(day, *(number.label(name) for name, number in _NUMBERS.items()))
        .where(
            UsageEvent.created_at >= _midnight(first),
            UsageEvent.created_at < _midnight(last + timedelta(days=1)),
        )
        .group_by(day)
    )

    if user_id is not None:
        query = query.where(UsageEvent.user_id == user_id)

    with engine.connect() as connection:
        found = {row["day"]: dict(row) for row in connection.execute(query).mappings()}

    quiet_day = dict.fromkeys(_NUMBERS, 0)
    days = [
        found.get(when, {"day": when, **quiet_day})
        for when in (first + timedelta(days=n) for n in range((last - first).days + 1))
    ]

    return {
        "days": days,
        "total": {name: sum(row[name] for row in days) for name in _NUMBERS},
    }


def _midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
