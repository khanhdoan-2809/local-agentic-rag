"""Accounts database against a REAL PostgreSQL: the users table and real logins."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from accounts_database import (
    BROWSER,
    CHAT_ORIGIN,
    PASSWORD,
    add_user,
    as_header,
    bearer,
    chats,
    cookie_name,
    new_login,
    portal_login,
    read,
    refresh,
    run,
    try_login,
)
from fakes import FakeCache, cite_first_evidence
from fastapi.testclient import TestClient
from redis import Redis
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.orm import Session

from rag_admin import api as admin_api
from rag_admin import cli
from rag_admin.api.dependencies import admin_tools
from rag_assistant.cache import RedisCache
from rag_assistant.jobs import IngestAudit
from rag_shared.auth import service
from rag_shared.auth.passwords import hash_password
from rag_shared.auth.service import find_principal
from rag_shared.auth.tokens import AccessTokens, hash_refresh_token
from rag_shared.db import Base, User, create_db_engine, database_is_up

pytestmark = pytest.mark.integration

def test_a_new_user_is_an_active_normal_user(owner):
    user_id = add_user(owner)

    with Session(owner) as session:
        user = session.get_one(User, user_id)

    assert (user.role, user.is_active, user.failed_login_count) == ("user", True, 0)
    assert user.created_at.tzinfo is not None


def test_an_email_belongs_to_one_user(owner):
    add_user(owner)

    with pytest.raises(IntegrityError, match="uq_users_email"):
        add_user(owner)


def test_an_unknown_role_is_refused(owner):
    with pytest.raises(IntegrityError, match="ck_users_role"):
        add_user(owner, role="boss")


@pytest.mark.parametrize("user", ["rag_chat", "rag_admin"])
def test_a_new_table_is_closed_to_the_apis(login, user):
    Base.metadata.create_all(login("rag_owner"))  # without the rights in create-tables.sql

    with (
        login(user).connect() as connection,
        pytest.raises(ProgrammingError, match="permission denied"),
    ):
        connection.execute(text("SELECT * FROM users"))


def test_database_is_up(owner):
    assert database_is_up(owner) is True


# --- Logging in over HTTP ---

@pytest.fixture
def client(chat_client) -> TestClient:
    return chat_client


def test_a_login_works_until_logout(client):
    headers = bearer(client)
    assert chats(client, headers) == 200

    assert client.post("/api/v1/auth/logout", headers=headers).status_code == 204

    assert chats(client, headers) == 401
    assert chats(client, bearer(client)) == 200  # a new login is not affected


def test_the_token_response_is_never_cached(client):
    response = try_login(client, email=" An@Example.com ")

    assert response.headers["Cache-Control"] == "no-store"
    assert response.json()["expires_in"] == 900


def test_every_refused_login_looks_the_same(client, owner):
    add_user(owner, email="off@example.com", password_hash=hash_password(PASSWORD))
    run(owner, "UPDATE users SET is_active = false WHERE email = 'off@example.com'")

    refused = [
        try_login(client, password="wrong"),
        try_login(client, email="nobody@example.com"),
        try_login(client, email="off@example.com"),
    ]

    assert {response.status_code for response in refused} == {401}
    assert {(r.json()["code"], r.json()["detail"]) for r in refused} == {
        ("invalid_credentials", "Invalid email or password")
    }


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE users SET is_active = false",
        "UPDATE auth_sessions SET expires_at = now()",
        "UPDATE auth_sessions SET app = 'admin'",
        "DELETE FROM users",
    ],
)
def test_a_change_in_the_database_ends_the_login_at_once(client, owner, change):
    headers = bearer(client)
    assert chats(client, headers) == 200

    run(owner, change)

    assert chats(client, headers) == 401


def test_a_new_role_counts_from_the_next_request(client, owner):
    headers = bearer(client)
    assert client.post("/api/v1/ingest", json={}, headers=headers).status_code == 202

    run(owner, "UPDATE users SET role = 'user'")

    assert client.post("/api/v1/ingest", json={}, headers=headers).status_code == 403


def test_an_ingest_is_in_the_audit_log(client, chat_db, owner, indexed_app, admin_account):
    indexed_app.ingest_audit = IngestAudit(chat_db)

    headers = bearer(client) | {"X-Request-ID": "trace-me"}
    client.post("/api/v1/ingest", json={"relative_path": "loan_policy.md"}, headers=headers)

    [row] = read(owner, "SELECT * FROM audit_logs")
    assert (row["actor_id"], row["action"]) == (admin_account, "CORPUS_INGEST_REQUESTED")
    assert (row["target_type"], row["target_id"]) == ("corpus", "loan_policy.md")
    assert (row["ip"], row["request_id"]) == ("testclient", "trace-me")


# --- With AUTH_CACHE_TTL_SECONDS=30. The tests above run with it off. ---


@pytest.fixture
def clock(indexed_app) -> list[float]:
    """Turns the login cache on. clock[0] is the time in it."""

    now = [100.0]
    indexed_app.auth_cache = FakeCache(ttl_seconds=30, clock=lambda: now[0])
    return now


def test_logout_still_counts_at_once_with_the_cache(client, clock):
    headers = bearer(client)
    assert chats(client, headers) == 200

    assert client.post("/api/v1/auth/logout", headers=headers).status_code == 204

    assert chats(client, headers) == 401


def test_the_copy_is_deleted_after_the_logout_is_saved(client, owner, indexed_app):
    # The other way round, a request in between would save the old login again.
    ended = []

    class WatchingCache(FakeCache):
        def delete(self, key: str) -> None:
            with owner.connect() as connection:
                ended.append(connection.scalar(text("SELECT revoked_at FROM auth_sessions")))
            super().delete(key)

    indexed_app.auth_cache = WatchingCache()
    client.post("/api/v1/auth/logout", headers=bearer(client))

    assert len(ended) == 1 and ended[0] is not None


def test_a_change_in_the_database_waits_for_the_copy_to_expire(client, owner, clock):
    headers = bearer(client)
    assert chats(client, headers) == 200

    run(owner, "UPDATE users SET is_active = false")
    assert chats(client, headers) == 200  # the price of the cache

    clock[0] += 30
    assert chats(client, headers) == 401


def test_with_redis_down_postgresql_decides(client, owner, indexed_app):
    down = Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.2)
    indexed_app.auth_cache = RedisCache(down, "test", ttl_seconds=30)
    headers = bearer(client)
    assert chats(client, headers) == 200

    run(owner, "UPDATE users SET is_active = false")

    assert chats(client, headers) == 401


def test_more_logins_at_once_than_database_connections(client):
    # Holding a connection while hashing the password would run the pool (10) dry.
    with ThreadPoolExecutor(20) as threads:
        responses = list(threads.map(lambda _: try_login(client), range(20)))

    assert [response.status_code for response in responses] == [200] * 20


def test_no_database_connection_is_held_during_the_llm_call(client, chat_db, indexed_app):
    held = []
    reply = cite_first_evidence("Max LTV is 80% [[{chunk_id}]].")

    class WatchingLLM:
        def complete(self, messages, tools=None):
            held.append(chat_db.pool.checkedout())
            return SimpleNamespace(choices=[SimpleNamespace(message=reply(messages))])

    indexed_app.agent.llm = WatchingLLM()
    body = {"message": "What is the max LTV?"}

    assert client.post("/api/v1/chat", json=body, headers=bearer(client)).status_code == 200
    assert held and set(held) == {0}


def test_a_dead_database_is_503_not_401(client, indexed_app):
    # A 401 would make every client throw away a good login.
    tokens = new_login(client)
    indexed_app.db_engine = create_db_engine("postgresql://rag_chat:x@127.0.0.1:9/rag")

    for response in (
        try_login(client),
        refresh(client, tokens),
        client.get("/api/v1/conversations", headers=as_header(tokens)),
    ):
        assert response.status_code == 503
        assert response.json()["code"] == "database_unavailable"
        assert int(response.headers["Retry-After"]) > 0


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE users SET role = 'admin'",
        "UPDATE users SET password_hash = 'x'",
        "INSERT INTO users (id, email, password_hash) VALUES (gen_random_uuid(), 'b', 'x')",
        "DELETE FROM users",
    ],
)
def test_the_chat_login_cannot_make_an_admin(chat_db, statement):
    with pytest.raises(ProgrammingError, match="permission denied"):
        run(chat_db, statement)


# --- Refresh tokens ---


def test_a_refresh_gives_a_new_pair_for_the_same_login(client):
    old = new_login(client)

    response = refresh(client, old)
    new = response.json()

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert set(new) == set(old)
    assert new["refresh_token"] != old["refresh_token"]
    assert (new["expires_in"], new["refresh_expires_in"]) == (900, 7 * 24 * 3600)
    assert chats(client, as_header(new)) == 200

    client.post("/api/v1/auth/logout", headers=as_header(new))

    assert chats(client, as_header(old)) == 401  # one login, whichever token ends it


def test_a_refresh_token_used_twice_ends_the_login(client, caplog):
    stolen = new_login(client)
    other_device = new_login(client)
    newest = refresh(client, stolen).json()

    replay = refresh(client, stolen)

    assert replay.status_code == 401
    assert replay.json()["code"] == "invalid_token"
    assert chats(client, as_header(stolen)) == 401
    assert chats(client, as_header(newest)) == 401
    assert refresh(client, newest).status_code == 401
    assert chats(client, as_header(other_device)) == 200

    refresh(client, stolen)  # nothing left to end, so nothing to report

    assert caplog.text.count("Refresh token used twice") == 1
    assert stolen["refresh_token"] not in caplog.text


def test_of_two_refreshes_at_once_only_one_works(client, monkeypatch):
    # Slow enough for both to have read the token before either has marked it as used.
    new_pair = service._new_pair

    def slow(*args):
        time.sleep(0.5)
        return new_pair(*args)

    tokens = new_login(client)
    monkeypatch.setattr(service, "_new_pair", slow)

    with ThreadPoolExecutor(2) as threads:
        responses = list(threads.map(lambda _: refresh(client, tokens), range(2)))

    assert sorted(response.status_code for response in responses) == [200, 401]
    assert chats(client, as_header(tokens)) == 401


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE refresh_tokens SET expires_at = now()",
        "UPDATE auth_sessions SET expires_at = now()",
        "UPDATE auth_sessions SET revoked_at = now()",
        "UPDATE auth_sessions SET app = 'admin'",
        "UPDATE users SET is_active = false",
        "DELETE FROM users",
    ],
)
def test_an_ended_login_cannot_be_refreshed(client, owner, caplog, change):
    tokens = new_login(client)
    run(owner, change)

    refused = [refresh(client, tokens), refresh(client, tokens)]

    assert [(r.status_code, r.json()["code"]) for r in refused] == [(401, "invalid_token")] * 2
    assert "used twice" not in caplog.text  # a slow client is not a thief


def test_refreshing_does_not_make_a_login_last_forever(client, owner):
    tokens = new_login(client)
    run(owner, "UPDATE auth_sessions SET expires_at = now() + interval '1 hour'")

    assert refresh(client, tokens).json()["refresh_expires_in"] <= 3600


def test_the_database_never_holds_a_usable_refresh_token(client, owner):
    tokens = new_login(client)

    with owner.connect() as connection:
        rows = connection.execute(text("SELECT * FROM refresh_tokens")).mappings().all()

    assert [row["token_hash"] for row in rows] == [hash_refresh_token(tokens["refresh_token"])]
    assert tokens["refresh_token"] not in str(rows)


def test_logout_everywhere_ends_every_login_of_this_user_only(client, owner, portal):
    add_user(owner, email="binh@example.com", password_hash=hash_password(PASSWORD))
    binh = new_login(client, email="binh@example.com")
    mine = [new_login(client), new_login(client)]
    portal_login(portal)

    response = client.post("/api/v1/auth/logout-all", headers=as_header(mine[0]))

    assert response.status_code == 204
    assert [chats(client, as_header(tokens)) for tokens in mine] == [401, 401]
    assert [refresh(client, tokens).status_code for tokens in mine] == [401, 401]
    assert portal.post(f"{BROWSER}/refresh").status_code == 401
    assert chats(client, as_header(binh)) == 200


def test_a_login_that_ends_early_also_leaves_the_cache(client, clock):
    stolen, everywhere = new_login(client), new_login(client)
    assert chats(client, as_header(stolen)) == chats(client, as_header(everywhere)) == 200

    refresh(client, stolen)
    refresh(client, stolen)
    assert chats(client, as_header(stolen)) == 401

    client.post("/api/v1/auth/logout-all", headers=as_header(new_login(client)))
    assert chats(client, as_header(everywhere)) == 401


# --- Login from a web page: the refresh token is in a cookie ---


def test_the_refresh_token_is_only_in_the_cookie(page):
    name = cookie_name(page)

    for request in (lambda: portal_login(page), lambda: page.post(f"{BROWSER}/refresh")):
        response = request()
        token = page.cookies[name]

        assert response.status_code == 200
        assert set(response.json()) == {"access_token", "token_type", "expires_in"}
        assert token not in response.text
        assert response.headers["Cache-Control"] == "no-store"
        assert response.headers["Set-Cookie"] == (
            f"{name}={token}; HttpOnly; Max-Age=604800; "
            "Path=/api/v1/auth/browser; SameSite=strict; Secure"
        )


def test_each_refresh_replaces_the_cookie(page):
    portal_login(page)
    name = cookie_name(page)
    old = page.cookies[name]
    page.post(f"{BROWSER}/refresh")

    replay = page.post(f"{BROWSER}/refresh", headers={"Cookie": f"{name}={old}"})

    assert (replay.status_code, replay.json()["code"]) == (401, "invalid_token")
    assert page.post(f"{BROWSER}/refresh").status_code == 401  # the newer one ended with it


@pytest.mark.parametrize("path", ["login", "refresh", "logout"])
def test_another_website_cannot_use_the_cookie(page, path):
    portal_login(page)
    own = page.headers.pop("Origin")
    body = {"email": "an@example.com", "password": PASSWORD}

    for origin in (
        None,
        "null",
        "https://evil.example.com",
        own.replace("https", "http"),
        f"{own}.evil.com",
    ):
        headers = {"Origin": origin} if origin else {}
        response = page.post(f"{BROWSER}/{path}", json=body, headers=headers)

        assert (response.status_code, response.json()["code"]) == (403, "origin_not_allowed")
        assert "Set-Cookie" not in response.headers

    assert page.post(f"{BROWSER}/refresh", headers={"Origin": own}).status_code == 200


@pytest.mark.parametrize("origin", ["", CHAT_ORIGIN])
def test_without_chat_origin_nobody_logs_in_from_a_page(chat_page, indexed_app, origin):
    indexed_app.settings = replace(indexed_app.settings, chat_origin="")

    response = chat_page.post(f"{BROWSER}/refresh", headers={"Origin": origin})

    assert (response.status_code, response.json()["code"]) == (403, "origin_not_allowed")


def test_everyone_can_log_in_to_the_chat_page(chat_page, owner):
    add_user(owner, email="binh@example.com", password_hash=hash_password(PASSWORD))

    tokens = portal_login(chat_page, email="binh@example.com").json()

    assert chats(chat_page, as_header(tokens)) == 200
    assert portal_login(chat_page, password="wrong").json()["code"] == "invalid_credentials"


def test_the_two_pages_share_a_host_without_ending_each_others_login(portal, chat_page):
    # As on localhost, where cookies ignore the port.
    portal_login(portal)
    portal_login(chat_page)
    pages = (portal, chat_page)
    jar = "; ".join(f"{cookie_name(page)}={page.cookies[cookie_name(page)]}" for page in pages)

    for page in pages:
        assert page.post(f"{BROWSER}/refresh", headers={"Cookie": jar}).status_code == 200


def test_logging_out_of_the_chat_page_also_leaves_the_cache(chat_page, clock):
    headers = as_header(portal_login(chat_page).json())
    assert chats(chat_page, headers) == 200

    chat_page.post(f"{BROWSER}/logout")

    assert chats(chat_page, headers) == 401


def test_only_admins_can_log_in_to_the_portal(portal, owner):
    add_user(owner, email="binh@example.com", password_hash=hash_password(PASSWORD))

    refused = [
        portal_login(portal, email="binh@example.com"),
        portal_login(portal, password="wrong"),
        portal_login(portal, email="nobody@example.com"),
    ]

    assert {(r.status_code, r.json()["code"], r.json()["detail"]) for r in refused} == {
        (401, "invalid_credentials", "Invalid email or password")
    }
    assert not portal.cookies


def test_an_admin_who_loses_the_role_loses_the_portal(portal, owner, admin_db):
    tokens = AccessTokens("a" * 32, audience="admin")
    access_token = portal_login(portal).json()["access_token"]
    assert find_principal(admin_db, tokens, access_token) is not None

    run(owner, "UPDATE users SET role = 'user'")

    assert find_principal(admin_db, tokens, access_token) is None
    assert portal.post(f"{BROWSER}/refresh").status_code == 401


def test_logging_out_needs_only_the_cookie(page):
    portal_login(page)
    name = cookie_name(page)
    token = page.cookies[name]

    response = page.post(f"{BROWSER}/logout")

    assert response.status_code == 204
    assert not page.cookies
    again = page.post(f"{BROWSER}/refresh", headers={"Cookie": f"{name}={token}"})
    assert again.status_code == 401
    assert page.post(f"{BROWSER}/refresh").status_code == 401  # no cookie at all
    assert page.post(f"{BROWSER}/logout").status_code == 204


@pytest.mark.parametrize("admin_secret", ["a" * 32, "s" * 32], ids=["own secret", "same secret"])
def test_each_api_refuses_the_tokens_of_the_other(client, portal, chat_db, admin_db, admin_secret):
    admin_tokens = AccessTokens(admin_secret, audience="admin")
    tools = replace(
        admin_api.app.dependency_overrides[admin_tools](), access_tokens=admin_tokens
    )
    admin_api.app.dependency_overrides[admin_tools] = lambda: tools
    chat = new_login(client)
    admin = portal_login(portal).json()
    admin_refresh = {"refresh_token": portal.cookies["refresh_token"]}

    def portal_call(path: str, tokens: dict[str, Any]) -> int:
        cookie = {"Cookie": f"refresh_token={tokens['refresh_token']}"}
        return portal.post(f"{BROWSER}/{path}", headers=cookie).status_code

    assert chats(client, as_header(admin)) == 401
    assert find_principal(admin_db, admin_tokens, chat["access_token"]) is None
    assert refresh(client, admin_refresh).status_code == 401
    assert portal_call("refresh", chat) == 401
    assert portal_call("logout", chat) == 204

    # And trying does no harm: both logins still work.
    assert refresh(client, chat).status_code == 200
    assert portal_call("refresh", admin_refresh) == 200


# --- local-rag-admin auth cleanup ---


@pytest.fixture
def clean_up(monkeypatch, database_url) -> Callable[[str], None]:
    """clean_up("rag_admin"): run the command as that database user."""

    def command(user: str) -> None:
        url = database_url.update_query_dict({"options": f"-c role={user}"})
        monkeypatch.setenv("DATABASE_URL", url.render_as_string(hide_password=False))
        monkeypatch.setattr(sys, "argv", ["local-rag-admin", "auth", "cleanup"])
        cli.main()

    return command


def test_cleanup_deletes_only_logins_that_ended_over_a_day_ago(
    client, owner, admin_db, clean_up, capsys
):
    logins = {
        "running": "interval '1 day'",
        "just ended": "interval '-23 hours'",
        "old": "interval '-25 hours'",
    }
    for age in logins.values():
        refresh(client, new_login(client))
        run(
            owner,
            f"UPDATE auth_sessions SET expires_at = now() + {age} "
            "WHERE expires_at > now() + interval '2 days'",
        )

    clean_up("rag_admin")

    assert capsys.readouterr().out == "Deleted 1 ended logins.\n"
    with owner.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM auth_sessions")) == 2
        assert connection.scalar(text("SELECT count(*) FROM refresh_tokens")) == 4


def test_cleanup_deletes_old_password_tokens(owner, admin_account, clean_up):
    for age in ("1 hour", "-23 hours", "-25 hours"):
        run(
            owner,
            "INSERT INTO password_reset_tokens (id, user_id, purpose, token_hash, expires_at) "
            f"SELECT gen_random_uuid(), id, 'reset', '{age}', now() + interval '{age}' "
            "FROM users",
        )

    clean_up("rag_admin")

    left = read(owner, "SELECT token_hash FROM password_reset_tokens ORDER BY expires_at")
    assert [row["token_hash"] for row in left] == ["-23 hours", "1 hour"]


def test_the_chat_api_cannot_delete_logins(chat_db, clean_up):
    with pytest.raises(SystemExit, match="permission denied"):
        clean_up("rag_chat")
