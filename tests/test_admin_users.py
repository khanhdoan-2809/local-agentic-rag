"""The admin API over HTTP, against a real PostgreSQL: users, logins, tokens, audit log."""

from __future__ import annotations

import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from accounts_database import (
    ORIGIN,
    PASSWORD,
    add_user,
    as_header,
    bearer,
    chats,
    new_login,
    portal_login,
    read,
    run,
    try_login,
)
from fastapi.testclient import TestClient
from sqlalchemy.exc import ProgrammingError

from rag_admin import api as admin_api
from rag_admin import users
from rag_shared.auth.passwords import hash_password

pytestmark = pytest.mark.integration

USERS = "/api/v1/admin/users"
AUDIT = "/api/v1/admin/audit-logs"
RESET = "/api/v1/auth/password-reset"
NEW_PASSWORD = "correct horse battery staple"


def code(response) -> tuple[int, str]:
    return response.status_code, response.json()["code"]


def audit_rows(owner) -> list[dict]:
    return read(owner, "SELECT * FROM audit_logs ORDER BY created_at, id")


@pytest.fixture
def binh(owner) -> uuid.UUID:
    return add_user(
        owner,
        email="binh@example.com",
        full_name="Trần Bình",
        password_hash=hash_password(PASSWORD),
    )


# --- Who may call it ---


def admin_routes() -> list[tuple[str, str]]:
    return [
        (method.upper(), path.format(user_id=uuid.uuid4(), session_id=uuid.uuid4()))
        for path, operations in admin_api.app.openapi()["paths"].items()
        if path.startswith("/api/v1/admin/")
        for method in operations
    ]


def test_every_admin_route_needs_its_permission(portal, monkeypatch):
    from rag_shared.auth import permissions

    routes = admin_routes()
    assert len(routes) == 10

    for method, path in routes:
        assert code(portal.request(method, path, json={})) == (401, "invalid_token")

    headers = as_header(portal_login(portal).json())
    monkeypatch.setitem(permissions.ROLE_PERMISSIONS, permissions.Role.ADMIN, frozenset())

    for method, path in routes:
        assert code(portal.request(method, path, json={}, headers=headers)) == (
            403,
            "permission_denied",
        )


def test_the_chat_api_has_no_admin_routes(chat_client):
    headers = bearer(chat_client)

    for method, path in admin_routes():
        response = chat_client.request(method, path, json={}, headers=headers)
        assert code(response) == (404, "not_found")


# --- Creating ---


def test_a_new_user_chooses_the_password_with_the_token(admin, chat_client, owner):
    response = admin.post(
        USERS, json={"email": " Chi@Example.com ", "full_name": " Lê  Chi ", "role": "user"}
    )
    body = response.json()
    token = body["password_token"]

    assert response.status_code == 201
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["Location"] == f"{USERS}/{body['user']['id']}"
    assert (body["user"]["email"], body["user"]["full_name"]) == ("chi@example.com", "Lê Chi")
    assert body["user"]["has_password"] is False
    assert token["purpose"] == "setup"
    lifetime = datetime.fromisoformat(token["expires_at"]) - datetime.now(timezone.utc)
    assert timedelta(hours=23) < lifetime < timedelta(hours=25)

    done = chat_client.post(
        RESET, json={"token": token["token"], "new_password": NEW_PASSWORD}
    )

    assert done.status_code == 204
    assert try_login(chat_client, "chi@example.com", NEW_PASSWORD).status_code == 200
    assert admin.get(f"{USERS}/{body['user']['id']}").json()["has_password"] is True

    again = chat_client.post(RESET, json={"token": token["token"], "new_password": NEW_PASSWORD})
    assert code(again) == (401, "invalid_token")


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"email": "not an email"}, "body.email"),
        ({"email": "a@b"}, "body.email"),
        ({"email": "a\x00@example.com"}, "body.email"),
        ({"email": "chi@example.com", "role": "boss"}, "body.role"),
        ({"email": "chi@example.com", "full_name": "a\x00b"}, "body.full_name"),
        ({"email": "chi@example.com", "password": "x" * 20}, "body.password"),
        ({"email": "chi@example.com", "is_active": False}, "body.is_active"),
    ],
)
def test_bad_new_users_are_refused(admin, body, field):
    response = admin.post(USERS, json=body)

    assert code(response) == (422, "validation_failed")
    assert [error["field"] for error in response.json()["errors"]] == [field]


def test_an_email_is_taken_only_once(admin, binh, admin_account):
    taken = (409, "email_taken")

    assert code(admin.post(USERS, json={"email": "BINH@example.com"})) == taken
    response = admin.patch(f"{USERS}/{binh}", json={"email": "an@example.com"})
    assert code(response) == taken


# --- Listing ---


def test_the_list_filters_sorts_and_pages(admin, owner, binh):
    add_user(owner, email="chi_100%@example.com", full_name="Lê Chi", is_active=False)
    run(owner, "UPDATE users SET last_login_at = now() WHERE email = 'binh@example.com'")

    def emails(**query) -> list[str]:
        response = admin.get(USERS, params=query)
        assert response.status_code == 200, response.text
        return [user["email"].split("@")[0] for user in response.json()["items"]]

    assert emails(sort="created_at") == ["an", "binh", "chi_100%"]
    assert emails() == ["chi_100%", "binh", "an"]
    assert emails(sort="-last_login_at")[-1] == emails(sort="last_login_at")[-1] == "chi_100%"
    assert emails(q="BÌNH") == ["binh"]
    assert emails(q="Bi\u0300nh") == ["binh"]  # the same letters, typed as two characters
    assert emails(q="0%@") == ["chi_100%"]
    assert emails(q="_1") == ["chi_100%"]  # not a wildcard
    assert emails(role="admin") == ["an"]
    assert emails(is_active=False) == ["chi_100%"]
    assert emails(sort="created_at", limit=1, offset=1) == ["binh"]

    # Added by hand, without a token, but with a password.
    assert all(user["has_password"] for user in admin.get(USERS).json()["items"])

    page = admin.get(USERS, params={"limit": 1, "role": "user"}).json()
    assert (page["total"], page["limit"], page["offset"]) == (2, 1, 0)


@pytest.mark.parametrize(
    "query",
    [{"limit": 0}, {"limit": 101}, {"offset": -1}, {"sort": "email"}, {"q": "\x00"}],
)
def test_bad_list_parameters_are_refused(admin, query):
    assert code(admin.get(USERS, params=query)) == (422, "validation_failed")


def test_an_unknown_user_is_not_found(admin):
    unknown = f"{USERS}/{uuid.uuid4()}"

    for response in (
        admin.get(unknown),
        admin.patch(unknown, json={"is_active": False}),
        admin.post(f"{unknown}/password-reset"),
        admin.get(f"{unknown}/sessions"),
        admin.delete(f"{unknown}/sessions"),
    ):
        assert code(response) == (404, "user_not_found")

    response = admin.delete(f"{unknown}/sessions/{uuid.uuid4()}")
    assert code(response) == (404, "session_not_found")


# --- Changing ---


@pytest.mark.parametrize(
    ("change", "reason", "action"),
    [
        ({"is_active": False}, "disabled", "USER_DISABLED"),
        ({"role": "admin"}, "role_change", "USER_ROLE_CHANGED"),
        ({"email": "new@example.com"}, "email_change", "USER_UPDATED"),
    ],
)
def test_a_change_of_access_ends_all_logins_at_once(
    admin, chat_client, owner, binh, change, reason, action
):
    headers = bearer(chat_client, email="binh@example.com")
    assert chats(chat_client, headers) == 200
    assert admin.get(f"{USERS}/{binh}").json()["active_sessions"] == 1

    response = admin.patch(f"{USERS}/{binh}", json=change)

    assert response.status_code == 200
    assert response.json()["active_sessions"] == 0
    assert chats(chat_client, headers) == 401
    ended = read(owner, "SELECT revoke_reason FROM auth_sessions WHERE user_id = :u", u=binh)
    assert ended == [{"revoke_reason": reason}]
    [row] = audit_rows(owner)
    (name,) = change
    before = {"is_active": True, "role": "user", "email": "binh@example.com"}
    assert (row["action"], row["changes"]) == (action, {name: [before[name], change[name]]})


def test_a_new_name_leaves_the_logins_alone(admin, chat_client, binh):
    headers = bearer(chat_client, email="binh@example.com")

    response = admin.patch(f"{USERS}/{binh}", json={"full_name": "  "})

    assert response.json()["full_name"] is None
    assert chats(chat_client, headers) == 200


def test_a_request_that_changes_nothing_leaves_no_trace(admin, chat_client, owner, binh):
    headers = bearer(chat_client, email="binh@example.com")
    same = {"email": "Binh@example.com", "full_name": "Trần Bình", "role": "user"}

    for body in ({}, same, {"is_active": True}):
        assert admin.patch(f"{USERS}/{binh}", json=body).status_code == 200

    assert audit_rows(owner) == []
    assert chats(chat_client, headers) == 200


def test_several_changes_get_a_row_each(admin, owner, binh):
    admin.patch(
        f"{USERS}/{binh}", json={"full_name": "Bình", "role": "admin", "is_active": False}
    )
    admin.patch(f"{USERS}/{binh}", json={"is_active": True})

    actions = [row["action"] for row in audit_rows(owner)]
    assert sorted(actions[:3]) == ["USER_DISABLED", "USER_ROLE_CHANGED", "USER_UPDATED"]
    assert actions[3:] == ["USER_ENABLED"]


# --- The last admin ---


@pytest.mark.parametrize("change", [{"is_active": False}, {"role": "user"}])
def test_the_last_active_admin_stays(admin, owner, admin_account, change):
    add_user(owner, email="off@example.com", role="admin", is_active=False)

    response = admin.patch(f"{USERS}/{admin_account}", json=change)

    assert code(response) == (409, "last_admin")
    assert audit_rows(owner) == []

    add_user(owner, email="chi@example.com", role="admin")
    assert admin.patch(f"{USERS}/{admin_account}", json=change).status_code == 200


def test_two_admins_demoting_each_other_leave_one(owner, admin_db, admin_account, monkeypatch):
    from rag_shared.db.audit import Actor

    other = add_user(owner, email="chi@example.com", role="admin")
    both_started = threading.Barrier(2)
    lock_admins = users._lock_active_admins

    def together(db):
        both_started.wait(timeout=5)
        return lock_admins(db)

    monkeypatch.setattr(users, "_lock_active_admins", together)

    def demote(actor: uuid.UUID, target: uuid.UUID) -> str:
        try:
            users.update_user(admin_db, Actor(actor), target, {"role": "user"})
        except users.LastAdmin:
            return "refused"
        return "done"

    with ThreadPoolExecutor(2) as threads:
        results = list(
            threads.map(demote, [admin_account, other], [other, admin_account])
        )

    assert sorted(results) == ["done", "refused"]
    assert len(read(owner, "SELECT id FROM users WHERE role = 'admin'")) == 1


# --- Password reset ---


def test_a_reset_locks_out_whoever_has_the_old_password(admin, chat_client, owner, binh):
    headers = bearer(chat_client, email="binh@example.com")
    run(
        owner,
        "UPDATE users SET locked_until = now() + interval '1 hour', "
        "admin_locked_until = now() + interval '1 hour', failed_login_count = 3 "
        "WHERE id = :u",
        u=binh,
    )

    first = admin.post(f"{USERS}/{binh}/password-reset")
    second = admin.post(f"{USERS}/{binh}/password-reset").json()

    assert first.status_code == 201
    assert first.headers["Cache-Control"] == "no-store"
    lifetime = datetime.fromisoformat(second["expires_at"]) - datetime.now(timezone.utc)
    assert timedelta(minutes=29) < lifetime < timedelta(minutes=31)
    assert chats(chat_client, headers) == 401
    assert try_login(chat_client, "binh@example.com").status_code == 401

    def use(token: str):
        return chat_client.post(RESET, json={"token": token, "new_password": NEW_PASSWORD})

    assert code(use(first.json()["token"])) == (401, "invalid_token")  # the newer one replaced it
    assert use(second["token"]).status_code == 204
    # No lock is left either.
    assert try_login(chat_client, "binh@example.com", NEW_PASSWORD).status_code == 200


def test_disabling_also_cancels_a_token(admin, chat_client, binh):
    token = admin.post(f"{USERS}/{binh}/password-reset").json()["token"]
    admin.patch(f"{USERS}/{binh}", json={"is_active": False})
    admin.patch(f"{USERS}/{binh}", json={"is_active": True})

    response = chat_client.post(RESET, json={"token": token, "new_password": NEW_PASSWORD})

    assert code(response) == (401, "invalid_token")


def test_an_admin_sets_the_password_in_the_portal(admin, portal):
    created = admin.post(USERS, json={"email": "chi@example.com", "role": "admin"}).json()
    body = {"token": created["password_token"]["token"], "new_password": NEW_PASSWORD}

    assert portal.post(RESET, json=body, headers={"Authorization": ""}).status_code == 204
    assert portal_login(portal, "chi@example.com", NEW_PASSWORD).status_code == 200


# --- Logins ---


def test_an_admin_sees_and_ends_logins(admin, chat_client, owner, binh):
    phone = new_login(chat_client, email="binh@example.com")
    laptop = new_login(chat_client, email="binh@example.com")
    sessions = f"{USERS}/{binh}/sessions"

    page = admin.get(sessions).json()
    assert page["total"] == 2
    newest = page["items"][0]
    assert (newest["app"], newest["active"], newest["revoked_at"]) == ("chat", True, None)
    assert (newest["ip"], newest["user_agent"]) == ("testclient", "testclient")

    assert admin.delete(f"{sessions}/{newest['id']}").status_code == 204
    assert admin.delete(f"{sessions}/{newest['id']}").status_code == 204  # nothing left to do
    assert chats(chat_client, as_header(laptop)) == 401
    assert chats(chat_client, as_header(phone)) == 200

    assert admin.delete(sessions).status_code == 204
    assert admin.delete(sessions).status_code == 204
    assert chats(chat_client, as_header(phone)) == 401
    assert {s["revoke_reason"] for s in admin.get(sessions).json()["items"]} == {"ended_by_admin"}
    # Two rows: the calls that ended nothing wrote none.
    assert [row["action"] for row in audit_rows(owner)] == ["SESSION_REVOKED"] * 2


def test_a_login_of_someone_else_is_not_found(admin, chat_client, owner, binh, admin_account):
    new_login(chat_client, email="binh@example.com")
    [session] = read(owner, "SELECT id FROM auth_sessions WHERE user_id = :u", u=binh)

    response = admin.delete(f"{USERS}/{admin_account}/sessions/{session['id']}")

    assert code(response) == (404, "session_not_found")


def test_a_login_nobody_used_for_a_week_is_not_active(admin, chat_client, owner, binh):
    new_login(chat_client, email="binh@example.com")
    run(owner, "UPDATE auth_sessions SET last_used_at = now() - interval '8 days' "
               "WHERE user_id = :u", u=binh)

    assert admin.get(f"{USERS}/{binh}").json()["active_sessions"] == 0
    assert admin.get(f"{USERS}/{binh}/sessions").json()["items"][0]["active"] is False


# --- The audit log ---


def test_the_audit_log_says_who_did_what_to_whom(admin, owner, binh, admin_account):
    admin.patch(
        f"{USERS}/{binh}", json={"role": "admin"}, headers={"X-Request-ID": "trace-me"}
    )
    admin.post(f"{USERS}/{binh}/password-reset")

    page = admin.get(AUDIT).json()

    assert page["total"] == 2
    assert [item["action"] for item in page["items"]] == [
        "PASSWORD_RESET_ISSUED",
        "USER_ROLE_CHANGED",
    ]
    item = page["items"][1]
    assert (item["actor_id"], item["actor_email"]) == (str(admin_account), "an@example.com")
    assert (item["target_id"], item["target_email"]) == (str(binh), "binh@example.com")
    assert item["changes"] == {"role": ["user", "admin"]}
    assert (item["ip"], item["request_id"]) == ("testclient", "trace-me")

    def total(**query) -> int:
        response = admin.get(AUDIT, params=query)
        assert response.status_code == 200, response.text
        return response.json()["total"]

    assert total(action="USER_ROLE_CHANGED") == 1
    assert total(actor_id=str(binh)) == 0
    assert total(target_id=str(binh)) == 2
    assert total(**{"from": page["items"][0]["created_at"]}) == 1
    assert total(to=page["items"][0]["created_at"]) == 1
    # A time without a zone could mean two different moments.
    response = admin.get(AUDIT, params={"from": "2026-01-01T00:00:00"})
    assert code(response) == (422, "validation_failed")


@pytest.mark.parametrize("user", ["rag_chat", "rag_admin"])
@pytest.mark.parametrize(
    "statement",
    ["UPDATE audit_logs SET action = 'x'", "DELETE FROM audit_logs", "TRUNCATE audit_logs"],
)
def test_nobody_can_rewrite_the_audit_log(owner, login, user, statement):
    with pytest.raises(ProgrammingError, match="permission denied"):
        run(login(user), statement)


@pytest.mark.parametrize(
    "call",
    [
        lambda admin, binh: admin.post(USERS, json={"email": "chi@example.com"}),
        lambda admin, binh: admin.patch(f"{USERS}/{binh}", json={"is_active": False}),
        lambda admin, binh: admin.post(f"{USERS}/{binh}/password-reset"),
        lambda admin, binh: admin.delete(f"{USERS}/{binh}/sessions"),
    ],
    ids=["create", "disable", "reset", "end logins"],
)
def test_without_an_audit_row_nothing_changes(admin, chat_client, owner, binh, call):
    headers = bearer(chat_client, email="binh@example.com")
    state = "SELECT id, email, is_active, password_hash FROM users ORDER BY id"
    before = read(owner, state)
    run(owner, "REVOKE INSERT ON audit_logs FROM rag_admin")
    client = TestClient(
        admin_api.app, base_url=ORIGIN, headers=admin.headers, raise_server_exceptions=False
    )

    assert call(client, binh).status_code == 500

    assert read(owner, state) == before
    assert read(owner, "SELECT * FROM password_reset_tokens") == []
    assert chats(chat_client, headers) == 200


def test_no_secret_reaches_a_response_a_row_or_a_log(admin, chat_client, owner, binh, caplog):
    created = admin.post(USERS, json={"email": "chi@example.com"}).json()
    chi = f"{USERS}/{created['user']['id']}"
    reset = admin.post(f"{USERS}/{binh}/password-reset").json()
    tokens = [created["password_token"]["token"], reset["token"]]
    chat_client.post(RESET, json={"token": tokens[1], "new_password": NEW_PASSWORD})
    admin.patch(chi, json={"is_active": False})

    pages = [admin.get(path).text for path in (USERS, chi, f"{chi}/sessions", AUDIT)]
    hashes = [row["password_hash"] for row in read(owner, "SELECT password_hash FROM users")]
    hashes += [row["token_hash"] for row in read(owner, "SELECT * FROM password_reset_tokens")]
    seen = "\n".join([*pages, json.dumps(audit_rows(owner), default=str), caplog.text])

    assert len(hashes) == 5
    for secret in [*tokens, *hashes, NEW_PASSWORD, "$argon2"]:
        assert secret not in seen
