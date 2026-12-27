"""Login building blocks without a database: passwords, access tokens, permissions.

Real logins against PostgreSQL are in test_database_integration.py.
"""

from __future__ import annotations

import base64
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
import pytest

from rag_assistant.auth import passwords
from rag_assistant.auth.passwords import DUMMY_HASH, hash_password, verify_password
from rag_assistant.auth.permissions import Permission, Principal, Role
from rag_assistant.auth.tokens import ISSUER, AccessTokens, TokenClaims

PASSWORD = "correct horse battery"
SECRET = "s" * 32
USER_ID, SESSION_ID = uuid.uuid4(), uuid.uuid4()


# ---------- passwords ----------


def test_only_the_right_password_is_accepted():
    stored = hash_password(PASSWORD)

    assert verify_password(PASSWORD, stored) is True
    assert verify_password("wrong horse battery", stored) is False


def test_the_same_password_gets_a_new_hash_each_time():
    assert hash_password(PASSWORD) != hash_password(PASSWORD)


def test_two_ways_to_type_an_accent_are_the_same_password():
    one_character, letter_plus_accent = "caf\u00e9 horse battery", "cafe\u0301 horse battery"

    assert verify_password(letter_plus_accent, hash_password(one_character)) is True


# The second one is the password behind DUMMY_HASH.
@pytest.mark.parametrize("password", [PASSWORD, "nobody has this password"])
def test_an_unknown_user_is_always_refused(password):
    assert verify_password(password, None) is False


def test_an_unknown_user_still_costs_one_hash_check(monkeypatch):
    checked = []
    monkeypatch.setattr(passwords._hasher, "verify", lambda _, stored: checked.append(stored))

    verify_password(PASSWORD, None)

    assert checked == [DUMMY_HASH]


# ---------- access tokens ----------


def forge(secret: str = SECRET, algorithm: str = "HS256", **changes: Any) -> str:
    """A valid token, except for the changes. None removes a claim."""

    now = datetime.now(timezone.utc)
    claims = {
        "iss": ISSUER,
        "aud": "chat",
        "sub": str(USER_ID),
        "sid": str(SESSION_ID),
        "iat": now,
        "exp": now + timedelta(minutes=15),
    } | changes
    return jwt.encode(
        {name: value for name, value in claims.items() if value is not None},
        secret,
        algorithm=algorithm,
    )


def unsigned() -> str:
    header = base64.urlsafe_b64encode(json.dumps({"alg": "none", "typ": "JWT"}).encode())
    return f"{header.rstrip(b'=').decode()}.{forge().split('.')[1]}."


def test_a_token_says_who_is_calling():
    tokens = AccessTokens(SECRET, audience="chat")

    assert tokens.read(tokens.create(USER_ID, SESSION_ID)) == TokenClaims(USER_ID, SESSION_ID)
    assert tokens.read(forge()) is not None  # so the forged ones below fail for one reason


@pytest.mark.parametrize(
    "token",
    [
        pytest.param(forge(secret="x" * 32), id="another secret"),
        pytest.param(forge(aud="admin"), id="for the admin API"),
        pytest.param(forge(iss="evil"), id="another issuer"),
        pytest.param(forge(secret="s" * 64, algorithm="HS512"), id="another algorithm"),
        pytest.param(unsigned(), id="no signature"),
        pytest.param(forge(exp=datetime(2020, 1, 1, tzinfo=timezone.utc)), id="expired"),
        pytest.param(forge(exp=None), id="never expires"),
        pytest.param(forge(sid=None), id="no session"),
        pytest.param(forge(sub="boss"), id="user is not an ID"),
        pytest.param("", id="empty"),
        pytest.param("a.b.\x00", id="junk"),
    ],
)
def test_a_forged_token_is_refused(token):
    assert AccessTokens(SECRET, audience="chat").read(token) is None


def test_a_weak_secret_stops_the_start():
    with pytest.raises(ValueError, match="at least 32 bytes"):
        AccessTokens("s" * 31, audience="chat")


def test_the_secret_is_not_printed():
    assert SECRET not in repr(AccessTokens(SECRET, audience="chat"))


# ---------- permissions ----------


@pytest.mark.parametrize(("role", "allowed"), [(Role.USER, False), (Role.ADMIN, True)])
def test_only_admins_manage_the_documents(role, allowed):
    principal = Principal(USER_ID, SESSION_ID, role)

    assert principal.can(Permission.CORPUS_MANAGE) is allowed
    assert principal.can(Permission.CHAT_USE)
