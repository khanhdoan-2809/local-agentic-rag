"""Guessing passwords: the login lock, the limit per address, and choosing a new password."""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest
from accounts_database import (
    BROWSER,
    PASSWORD,
    add_user,
    as_header,
    bearer,
    chats,
    new_login,
    portal_login,
    read,
    refresh,
    run,
    try_login,
)
from fakes import make_limiter
from fastapi.testclient import TestClient
from sqlalchemy.exc import ProgrammingError
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from rag_admin import api as admin_api
from rag_admin.api.dependencies import admin_tools
from rag_assistant import api
from rag_shared import rate_limit
from rag_shared.auth import passwords
from rag_shared.auth.passwords import (
    PasswordNotAllowed,
    PasswordsBusy,
    check_new_password,
    hash_password,
    verify_password,
)
from rag_shared.rate_limit import MemoryRateLimiter

NEW_PASSWORD = "correct horse battery staple"
MINE = "/api/v1/users/me/password"
integration = pytest.mark.integration


def code(response) -> tuple[int, str]:
    return response.status_code, response.json()["code"]


REFUSED = (401, "invalid_credentials")


# --- Which passwords are allowed ---


@pytest.mark.parametrize(
    "password",
    ["x" * 14, "x" * 129, "someone.with.a.long.name@example.com", "Someone.With.A.Long.Name"],
)
def test_weak_passwords_are_refused(password):
    with pytest.raises(PasswordNotAllowed):
        check_new_password(password, "someone.with.a.long.name@example.com")


@pytest.mark.parametrize("password", ["x" * 15, "x" * 128, "mật khẩu của tôi dài"])
def test_long_passwords_need_no_digits_or_symbols(password):
    check_new_password(password, "an@example.com")


def test_no_password_opens_an_account_without_one(monkeypatch):
    monkeypatch.setattr(passwords.secrets, "token_urlsafe", lambda n: "guessed")
    empty = passwords.unusable_password()

    assert verify_password("guessed", empty.removeprefix("!"))
    assert not verify_password("guessed", empty)


def test_password_checks_wait_for_a_slot_and_then_give_up(monkeypatch):
    monkeypatch.setattr(passwords, "_slots", threading.BoundedSemaphore(1))
    monkeypatch.setattr(passwords, "WAIT_SECONDS", 0.05)

    with passwords._slot(), pytest.raises(PasswordsBusy):
        verify_password("x", None)

    assert verify_password("x", None) is False  # the slot is free again


def test_too_many_password_checks_are_a_503(monkeypatch, indexed_app):
    def busy(*args):
        raise PasswordsBusy

    monkeypatch.setattr(api.dependencies, "get_application", lambda: indexed_app)
    monkeypatch.setattr(api.dependencies, "login_tools", busy)

    response = try_login(TestClient(api.app))

    assert code(response) == (503, "server_busy")
    assert int(response.headers["Retry-After"]) > 0


# --- The limit per address ---


def test_the_limiter_in_memory_counts_per_client_and_minute(monkeypatch):
    now = [610.0]
    monkeypatch.setattr(rate_limit.time, "time", lambda: now[0])
    limiter = MemoryRateLimiter(2)

    assert [limiter.check("a").allowed for _ in range(3)] == [True, True, False]
    assert limiter.check("a").retry_after == 50
    assert limiter.check("b").allowed

    now[0] = 660.0
    assert limiter.check("a").allowed


def test_the_limiter_in_memory_can_be_off():
    limiter = MemoryRateLimiter(0)

    assert all(limiter.check("a").allowed for _ in range(100))


@integration
def test_logins_are_limited_per_address(chat_client, indexed_app):
    tokens = new_login(chat_client)
    indexed_app.login_rate_limiter = make_limiter(2)

    answers = [try_login(chat_client, password="wrong").status_code for _ in range(3)]

    assert answers == [401, 401, 429]
    limited = try_login(chat_client)
    assert code(limited) == (429, "rate_limited")
    assert int(limited.headers["Retry-After"]) > 0
    # Someone failing to log in must not end the logins of others at this address.
    assert refresh(chat_client, tokens).status_code == 200


@integration
def test_page_loads_have_a_higher_limit_than_logins(chat_page, indexed_app):
    portal_login(chat_page)
    indexed_app.login_rate_limiter = make_limiter(1)
    indexed_app.refresh_rate_limiter = make_limiter(3)

    answers = [chat_page.post(f"{BROWSER}/refresh").status_code for _ in range(4)]

    assert answers == [200, 200, 200, 429]


@integration
def test_portal_logins_are_limited_too(portal):
    tools = replace(
        admin_api.app.dependency_overrides[admin_tools](), login_limiter=MemoryRateLimiter(1)
    )
    admin_api.app.dependency_overrides[admin_tools] = lambda: tools

    assert portal_login(portal).status_code == 200
    assert code(portal_login(portal)) == (429, "rate_limited")
    assert portal.post(f"{BROWSER}/refresh").status_code == 200


def behind_proxy(caller: str) -> TestClient:
    """The chat API as uvicorn runs it with FORWARDED_ALLOW_IPS=10.0.0.2."""

    app = ProxyHeadersMiddleware(api.app, trusted_hosts="10.0.0.2")  # type: ignore[arg-type]
    return TestClient(app, client=(caller, 1234))  # type: ignore[arg-type]


def from_browser(client: TestClient, address: str) -> int:
    return client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@example.com", "password": "x"},
        headers={"X-Forwarded-For": address},
    ).status_code


@integration
def test_browsers_behind_the_ui_have_separate_limits(chat_client, indexed_app):
    indexed_app.login_rate_limiter = make_limiter(1)
    ui = behind_proxy("10.0.0.2")

    assert [from_browser(ui, "1.1.1.1") for _ in range(2)] == [401, 429]
    assert from_browser(ui, "2.2.2.2") == 401


@integration
def test_nobody_else_can_make_up_an_address(chat_client, indexed_app):
    indexed_app.login_rate_limiter = make_limiter(1)
    stranger = behind_proxy("10.0.0.9")

    assert [from_browser(stranger, f"1.1.1.{n}") for n in range(2)] == [401, 429]


@integration
def test_the_login_keeps_the_address_of_the_browser(chat_client, owner):
    behind_proxy("10.0.0.2").post(
        "/api/v1/auth/login",
        json={"email": "an@example.com", "password": PASSWORD},
        headers={"X-Forwarded-For": "1.1.1.1", "User-Agent": "x" * 400},
    )

    assert read(owner, "SELECT ip, user_agent FROM auth_sessions") == [
        {"ip": "1.1.1.1", "user_agent": "x" * 300}
    ]


# --- The login lock ---


@integration
def test_five_wrong_passwords_lock_the_account(chat_client, owner, caplog):
    caplog.set_level(logging.INFO)
    wrong = [try_login(chat_client, password="wrong") for _ in range(5)]
    locked = try_login(chat_client)
    nobody = try_login(chat_client, email="nobody@example.com")

    assert {code(r) for r in [*wrong, locked, nobody]} == {REFUSED}
    assert len({r.json()["detail"] for r in [*wrong, locked, nobody]}) == 1
    assert "nobody@example.com" not in caplog.text

    # Failing on does not make it longer.
    [before] = read(owner, "SELECT locked_until FROM users")
    try_login(chat_client, password="wrong")
    assert read(owner, "SELECT locked_until FROM users") == [before]

    run(owner, "UPDATE users SET locked_until = now()")
    assert try_login(chat_client).status_code == 200


@integration
def test_a_good_login_forgets_the_failures(chat_client):
    for _ in range(2):
        for _ in range(4):
            assert try_login(chat_client, password="wrong").status_code == 401
        assert try_login(chat_client).status_code == 200


@integration
def test_failures_at_the_same_moment_all_count(chat_client, owner):
    with ThreadPoolExecutor(4) as threads:
        list(threads.map(lambda _: try_login(chat_client, password="wrong"), range(4)))

    assert read(owner, "SELECT failed_login_count AS n FROM users") == [{"n": 4}]


@integration
def test_chat_and_the_portal_lock_separately(chat_client, portal):
    for _ in range(5):
        try_login(chat_client, password="wrong")

    assert try_login(chat_client).status_code == 401
    assert portal_login(portal).status_code == 200

    for _ in range(5):
        portal_login(portal, password="wrong")

    assert code(portal_login(portal)) == REFUSED


@integration
@pytest.mark.parametrize(
    "change",
    [
        "UPDATE users SET is_active = false",
        "UPDATE users SET password_hash = 'x'",
        "UPDATE users SET locked_until = now() + interval '1 hour'",
    ],
)
def test_a_change_during_the_password_check_still_counts(
    chat_client, owner, monkeypatch, change
):
    from rag_shared.auth import service

    def slow(password, password_hash):
        run(owner, change)
        return True

    monkeypatch.setattr(service, "verify_password", slow)

    assert code(try_login(chat_client)) == REFUSED
    assert read(owner, "SELECT id FROM auth_sessions") == []


# --- Changing your own password ---


@pytest.fixture
def binh(owner) -> None:
    add_user(owner, email="binh@example.com", password_hash=hash_password(PASSWORD))


def change(client: TestClient, headers: dict, current: str = PASSWORD, new: str = NEW_PASSWORD):
    return client.post(
        MINE, json={"current_password": current, "new_password": new}, headers=headers
    )


@integration
def test_a_user_changes_the_password_in_chat(chat_client, owner, binh):
    this, other = (new_login(chat_client, email="binh@example.com") for _ in range(2))

    assert change(chat_client, as_header(this)).status_code == 204

    assert chats(chat_client, as_header(this)) == 200
    assert chats(chat_client, as_header(other)) == 401
    assert try_login(chat_client, "binh@example.com").status_code == 401
    assert try_login(chat_client, "binh@example.com", NEW_PASSWORD).status_code == 200
    [user] = read(owner, "SELECT * FROM users WHERE email = 'binh@example.com'")
    assert user["password_changed_at"] is not None


@integration
def test_an_admin_changes_it_in_the_portal_only(chat_client, portal):
    chat = bearer(chat_client)
    here = as_header(portal_login(portal).json())

    assert code(change(chat_client, chat)) == (403, "permission_denied")
    assert change(portal, here).status_code == 204

    assert chats(chat_client, chat) == 401
    assert portal.get("/api/v1/users/me", headers=here).status_code == 200
    assert portal_login(portal, password=NEW_PASSWORD).status_code == 200


@integration
def test_a_new_password_must_follow_the_rules(chat_client, binh):
    headers = bearer(chat_client, email="binh@example.com")

    response = change(chat_client, headers, new="too short")

    assert code(response) == (422, "validation_failed")
    assert [e["field"] for e in response.json()["errors"]] == ["body.new_password"]
    assert "too short" not in response.text


@integration
def test_a_stolen_login_cannot_guess_the_password(chat_client, binh):
    headers = bearer(chat_client, email="binh@example.com")

    for _ in range(5):
        assert code(change(chat_client, headers, "wrong")) == (400, "invalid_credentials")

    # The right one no longer helps: the account is locked.
    assert code(change(chat_client, headers)) == (400, "invalid_credentials")
    assert try_login(chat_client, "binh@example.com").status_code == 401


@integration
def test_your_own_profile(chat_client, portal):
    for client, headers in (
        (chat_client, bearer(chat_client)),
        (portal, as_header(portal_login(portal).json())),
    ):
        profile = client.get("/api/v1/users/me", headers=headers).json()
        assert set(profile) == {"id", "email", "full_name", "role"}
        assert (profile["email"], profile["role"]) == ("an@example.com", "admin")


# --- What the chat database user can and can't do with passwords ---


@integration
@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE users SET admin_locked_until = now()",
        "UPDATE users SET is_active = true",
        "INSERT INTO password_reset_tokens (id, user_id, purpose, token_hash, expires_at) "
        "SELECT gen_random_uuid(), id, 'reset', 'x', now() + interval '1 hour' FROM users",
        "UPDATE password_reset_tokens SET used_at = NULL",
        "SELECT * FROM audit_logs",
        "SELECT * FROM usage_events",
    ],
)
def test_chat_has_no_right_to_more(chat_db, statement):
    with pytest.raises(ProgrammingError, match="permission denied"):
        run(chat_db, statement)


@integration
def test_chat_cannot_change_an_admins_password_with_the_function(chat_db, owner, admin_account):
    [user] = read(chat_db, "SELECT id, password_hash FROM users")

    changed = "SELECT change_user_password(:id, :old, 'new') AS ok"
    with chat_db.begin() as connection:
        from sqlalchemy import text

        assert connection.scalar(
            text(changed), {"id": user["id"], "old": user["password_hash"]}
        ) is False

    assert read(owner, "SELECT password_hash FROM users") == [
        {"password_hash": user["password_hash"]}
    ]


@integration
def test_a_stored_token_hash_is_no_token(chat_client, admin, chat_db, binh):
    [user] = read(chat_db, "SELECT id FROM users WHERE email = 'binh@example.com'")
    admin.post(f"/api/v1/admin/users/{user['id']}/password-reset")
    [row] = read(chat_db, "SELECT token_hash FROM password_reset_tokens")

    response = chat_client.post(
        "/api/v1/auth/password-reset",
        json={"token": row["token_hash"], "new_password": NEW_PASSWORD},
    )

    assert code(response) == (401, "invalid_token")


@integration
@pytest.mark.parametrize(
    "change",
    [
        "UPDATE password_reset_tokens SET expires_at = now()",
        "UPDATE password_reset_tokens SET used_at = now()",
        "UPDATE users SET is_active = false",
    ],
)
def test_the_database_checks_a_token_again(admin, chat_db, owner, binh, change):
    """A second request may use it while this one is hashing the password."""

    [user] = read(owner, "SELECT id FROM users WHERE email = 'binh@example.com'")
    token = admin.post(f"/api/v1/admin/users/{user['id']}/password-reset").json()["token"]
    run(owner, change)

    assert read(chat_db, "SELECT use_password_token(:t, 'new') AS id", t=token) == [{"id": None}]


@integration
def test_the_portal_origin_is_not_needed_to_use_a_token(portal):
    # The token itself is the proof, and no cookie is involved.
    portal.headers.pop("Origin")

    response = portal.post(
        "/api/v1/auth/password-reset", json={"token": "x", "new_password": NEW_PASSWORD}
    )

    assert code(response) == (401, "invalid_token")

