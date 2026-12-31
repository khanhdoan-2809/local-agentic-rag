from __future__ import annotations

import secrets
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from threading import BoundedSemaphore

from pwdlib import PasswordHash

_hasher = PasswordHash.recommended()  # Argon2id

# Each one takes 64 MB while it runs. Without a limit, a burst of logins could
# use up the server's memory.
MAX_AT_ONCE = 4
WAIT_SECONDS = 2
_slots = BoundedSemaphore(MAX_AT_ONCE)

MIN_LENGTH = 15
MAX_LENGTH = 128


class PasswordsBusy(Exception):
    """Too many passwords are being checked right now."""


# In front of a hash that no password opens.
NO_PASSWORD = "!"


class PasswordNotAllowed(ValueError):
    """The message is for the user."""


@contextmanager
def _slot() -> Iterator[None]:
    if not _slots.acquire(timeout=WAIT_SECONDS):
        raise PasswordsBusy

    try:
        yield
    finally:
        _slots.release()


def _normalize(password: str) -> str:
    return unicodedata.normalize("NFKC", password)


def hash_password(password: str) -> str:
    with _slot():
        return _hasher.hash(_normalize(password))


# Checked when the email is unknown, so both cases take the same time.
DUMMY_HASH = hash_password("nobody has this password")


def verify_password(password: str, password_hash: str | None) -> bool:
    """password_hash is None when no user has this email. No password takes as long as a wrong one."""

    with _slot():
        matches = _hasher.verify(
            _normalize(password), (password_hash or DUMMY_HASH).removeprefix(NO_PASSWORD)
        )

    return matches and password_hash is not None and has_password(password_hash)


def has_password(password_hash: str) -> bool:
    """False for a new user, and after a reset, until they choose one."""

    return not password_hash.startswith(NO_PASSWORD)


def unusable_password() -> str:
    return NO_PASSWORD + hash_password(secrets.token_urlsafe(32))


def check_new_password(password: str, email: str) -> None:
    """Raises PasswordNotAllowed. Long, and no rules about digits or symbols (NIST)."""

    password = _normalize(password)

    if not MIN_LENGTH <= len(password) <= MAX_LENGTH:
        raise PasswordNotAllowed(
            f"The password must have {MIN_LENGTH} to {MAX_LENGTH} characters"
        )

    if password.casefold() in (email, email.partition("@")[0]):
        raise PasswordNotAllowed("The password must not be your email address")
