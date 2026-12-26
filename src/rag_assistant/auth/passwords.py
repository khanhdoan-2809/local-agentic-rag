from __future__ import annotations

import unicodedata

from pwdlib import PasswordHash

_hasher = PasswordHash.recommended()  # Argon2id


def _normalize(password: str) -> str:
    return unicodedata.normalize("NFKC", password)


def hash_password(password: str) -> str:
    return _hasher.hash(_normalize(password))


# Checked when the email is unknown, so both cases take the same time.
DUMMY_HASH = hash_password("nobody has this password")


def verify_password(password: str, password_hash: str | None) -> bool:
    """password_hash is None when no user has this email."""

    matches = _hasher.verify(_normalize(password), password_hash or DUMMY_HASH)

    return matches and password_hash is not None
