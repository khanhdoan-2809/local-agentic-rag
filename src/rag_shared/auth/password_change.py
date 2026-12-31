"""How users choose a password: with a token from an admin, or knowing the old one.

The chat API's database user may not write passwords. It calls two functions
that live in the database, see deploy/create-tables.sql.
"""

from __future__ import annotations

import logging
import uuid
from enum import Enum, auto

from sqlalchemy import Engine, func, select, update
from sqlalchemy.orm import Session

from ..db import AuthSession, PasswordResetToken, User
from ..observability import log_fields
from . import lockout
from .passwords import check_new_password, hash_password, verify_password
from .permissions import Principal
from .sessions import EndReason, end_sessions
from .tokens import hash_refresh_token

logger = logging.getLogger(__name__)


def set_password_with_token(
    engine: Engine, app: str, token: str, new_password: str
) -> list[uuid.UUID] | None:
    """
    The logins this ended, or None when the token is unknown, used or expired.

    Raises PasswordNotAllowed, and the token still works after that.
    """

    with Session(engine) as db:
        email = db.scalar(
            select(User.email)
            .join(PasswordResetToken, PasswordResetToken.user_id == User.id)
            .where(
                PasswordResetToken.token_hash == hash_refresh_token(token),
                PasswordResetToken.used_at.is_(None),
                PasswordResetToken.expires_at > func.now(),
                User.is_active,
            )
        )

    if email is None:
        logger.warning("Password token refused", extra=log_fields(app=app))
        return None

    check_new_password(new_password, email)
    new_hash = hash_password(new_password)

    with Session(engine) as db, db.begin():
        # Checks the token again: another request may have used it meanwhile.
        user_id = db.scalar(select(func.use_password_token(token, new_hash)))

        if user_id is None:
            return None

        db.execute(update(User).where(User.id == user_id).values(lockout.cleared(app)))
        ended = end_sessions(db, AuthSession.user_id == user_id, EndReason.PASSWORD_RESET)

    logger.info(
        "Password set with a token",
        extra=log_fields(user_id=user_id, app=app, ended_sessions=len(ended)),
    )
    return ended


class ChangeRefused(Enum):
    WRONG_PASSWORD = auto()  # or too many wrong ones: the caller isn't told which
    NOT_HERE = auto()


def change_own_password(
    engine: Engine, app: str, principal: Principal, current: str, new: str
) -> list[uuid.UUID] | ChangeRefused:
    """
    The other logins this ended. The one that made the change stays.

    Wrong passwords count for the login lock: a stolen access token must not
    become a way to guess the password.
    """

    with Session(engine) as db:
        user = db.get_one(User, principal.user_id)

        if app == "chat" and user.role != "user":
            return ChangeRefused.NOT_HERE

        is_open = db.scalar(select(lockout.is_open(app)).where(User.id == user.id))

    if not verify_password(current, user.password_hash) or not is_open:
        with Session(engine) as db, db.begin():
            locked = lockout.count_failure(db, app, user.id)

        logger.warning(
            "Password change refused", extra=log_fields(user_id=user.id, app=app, locked=locked)
        )
        return ChangeRefused.WRONG_PASSWORD

    check_new_password(new, user.email)
    new_hash = hash_password(new)

    with Session(engine) as db, db.begin():
        if not _save(db, app, user, new_hash):
            return ChangeRefused.WRONG_PASSWORD  # changed by someone else meanwhile

        db.execute(update(User).where(User.id == user.id).values(lockout.cleared(app)))
        ended = end_sessions(
            db,
            (AuthSession.user_id == user.id) & (AuthSession.id != principal.session_id),
            EndReason.PASSWORD_CHANGE,
        )

    logger.info(
        "Password changed", extra=log_fields(user_id=user.id, app=app, ended_sessions=len(ended))
    )
    return ended


def _save(db: Session, app: str, user: User, new_hash: str) -> bool:
    if app == "chat":
        change = func.change_user_password(user.id, user.password_hash, new_hash)
        return bool(db.scalar(select(change)))

    return (
        db.scalar(
            update(User)
            .where(User.id == user.id, User.password_hash == user.password_hash)
            .values(password_hash=new_hash, password_changed_at=func.now())
            .returning(User.id)
            .execution_options(synchronize_session=False)
        )
        is not None
    )
