"""The login lock: after 5 failures nobody can log in to the account for 15 minutes.

Chat and the portal count separately. Chat is much easier to reach, and with one
counter anyone could keep an admin out of the portal by failing there.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, case, func, or_, update
from sqlalchemy.orm import InstrumentedAttribute, Session

from ..db import User

MAX_FAILURES = 5
LOCK_TIME = timedelta(minutes=15)


_FAILURES: dict[str, InstrumentedAttribute[int]] = {
    "chat": User.failed_login_count,
    "admin": User.admin_failed_login_count,
}
_LOCKED_UNTIL: dict[str, InstrumentedAttribute[datetime | None]] = {
    "chat": User.locked_until,
    "admin": User.admin_locked_until,
}


def is_open(app: str) -> ColumnElement[bool]:
    until = _LOCKED_UNTIL[app]
    return or_(until.is_(None), until <= func.now())


def cleared(app: str) -> dict[InstrumentedAttribute[Any], Any]:
    """What to set in `users` to forget the failures and the lock."""

    return {_FAILURES[app]: 0, _LOCKED_UNTIL[app]: None}


def count_failure(db: Session, app: str, user_id: uuid.UUID) -> bool:
    """
    True when this failure locks the account.

    One statement, so failures at the same moment all count. While the account
    is locked nothing counts, or failing on would keep it locked forever.
    """

    failures, until = _FAILURES[app], _LOCKED_UNTIL[app]
    is_last = failures + 1 >= MAX_FAILURES

    locks = db.scalar(
        update(User)
        .where(User.id == user_id, is_open(app))
        .values(
            {
                failures: case((is_last, 0), else_=failures + 1),
                until: case((is_last, func.now() + LOCK_TIME), else_=None),
            }
        )
        .returning(until.is_not(None))
        .execution_options(synchronize_session=False)
    )

    return bool(locks)
