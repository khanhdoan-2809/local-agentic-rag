"""Logging in on the Streamlit page, against a scripted API.

Needs the `ui` extra. CI installs it, so there the tests FAIL without it.
Locally they are skipped.
"""

from __future__ import annotations

import importlib
import json as jsonlib
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

if not os.getenv("CI"):
    pytest.importorskip("streamlit")

requests = importlib.import_module("requests")
AppTest = importlib.import_module("streamlit.testing.v1").AppTest

APP = Path(__file__).resolve().parents[1] / "ui" / "app.py"


class ScriptedAPI:
    """Accepts any email with the password "right". Only knows the tokens it gave out."""

    def __init__(self) -> None:
        self.tokens: set[str] = set()
        self.refresh_tokens: set[str] = set()  # not used yet
        self.given_out = 0
        self.questions: list[tuple[str, str | None]] = []
        self.down = False
        self.during_refresh: Callable[[], None] = lambda: None
        self.refresh_status = 200

    def end_login(self) -> None:
        self.tokens.clear()
        self.refresh_tokens.clear()

    def new_pair(self, email: str) -> Any:
        self.given_out += 1
        pair = {"access_token": f"{email}-{self.given_out}", "expires_in": 900}
        pair |= {"refresh_token": f"r-{pair['access_token']}", "refresh_expires_in": 604800}
        self.tokens.add(pair["access_token"])
        self.refresh_tokens.add(pair["refresh_token"])
        return reply(200, pair)

    def refresh(self, token: str) -> Any:
        if self.refresh_status != 200:
            return reply(self.refresh_status, {"detail": "Database unavailable"})

        if token not in self.refresh_tokens:
            self.end_login()  # as the real API does when it sees a used one
            return reply(401, {"detail": "Invalid refresh token"})

        self.refresh_tokens.remove(token)
        self.during_refresh()
        return self.new_pair("refreshed")

    def request(self, method: str, url: str, json: Any = None, headers=None, timeout=None) -> Any:
        if self.down:
            raise requests.ConnectionError

        path = url.removeprefix("http://localhost:8000")
        token = (headers or {}).get("Authorization", "").removeprefix("Bearer ")

        if path == "/health":
            return reply(200, {"indexed_chunks": 1, "chat_model": "test"})

        if path == "/api/v1/auth/login":
            if json["password"] != "right":
                return reply(401, {"detail": "Invalid email or password"})

            return self.new_pair(json["email"])

        if path == "/api/v1/auth/refresh":
            return self.refresh(json["refresh_token"])

        if token not in self.tokens:
            return reply(401, {"detail": "Invalid token"})

        if path == "/api/v1/auth/logout":
            self.end_login()
            return reply(204)

        if path == "/api/v1/ingest":
            return reply(403, {"detail": "You don't have permission to do this"})

        assert path == "/api/v1/chat"
        self.questions.append((json["message"], json["session_id"]))
        answer = f"Answer to: {json['message']}"
        return reply(
            200, {"answer": answer, "session_id": "chat-1", "sources": [], "activities": []}
        )


def reply(status: int, body: dict | None = None) -> Any:
    response = requests.Response()
    response.status_code = status
    response._content = b"" if body is None else jsonlib.dumps(body).encode()
    return response


@pytest.fixture
def server(monkeypatch) -> ScriptedAPI:
    server = ScriptedAPI()
    monkeypatch.delenv("API_URL", raising=False)
    monkeypatch.setattr(requests, "request", server.request)
    return server


@pytest.fixture
def page(server) -> Any:
    return AppTest.from_file(str(APP), default_timeout=30).run()


def click(page: Any, label: str) -> None:
    next(button for button in page.button if button.label == label).click().run()
    assert not page.exception


def log_in(page: Any, email: str = "an@example.com", password: str = "right") -> None:
    page.text_input[0].input(email)
    page.text_input[1].input(password)
    click(page, "Đăng nhập")


def ask(page: Any, question: str) -> None:
    page.chat_input[0].set_value(question).run()
    assert not page.exception


def shown(page: Any) -> list[str]:
    return [message.markdown[0].value for message in page.chat_message if message.markdown]


def test_nobody_can_chat_before_logging_in(page):
    assert len(page.text_input) == 2
    assert not page.chat_input


@pytest.mark.parametrize(
    ("email", "password", "error"),
    [
        ("an@example.com", "wrong", "Email hoặc mật khẩu không đúng."),
        ("an@example.com", "", "Hãy nhập email và mật khẩu."),
        (" ", "right", "Hãy nhập email và mật khẩu."),
    ],
)
def test_a_refused_login_stays_on_the_form(page, email, password, error):
    log_in(page, email, password)

    assert [item.value for item in page.error] == [error]
    assert not page.chat_input


def test_the_api_being_down_is_not_a_wrong_password(page, server):
    server.down = True
    log_in(page)

    assert "Không kết nối được API" in page.error[0].value


def test_chat_continues_in_the_same_conversation(page, server):
    log_in(page)
    ask(page, "one")
    ask(page, "two")

    assert shown(page) == ["one", "Answer to: one", "two", "Answer to: two"]
    assert server.questions == [("one", None), ("two", "chat-1")]


def test_a_question_cut_off_by_the_end_of_the_login_is_answered_after_it(page, server):
    log_in(page)
    ask(page, "one")
    server.end_login()
    ask(page, "two")

    assert "Phiên đăng nhập đã kết thúc" in page.info[0].value
    assert not page.chat_input

    log_in(page, " An@Example.com ")

    assert shown(page) == ["one", "Answer to: one", "two", "Answer to: two"]
    assert server.questions == [("one", None), ("two", "chat-1")]


def test_after_15_minutes_the_page_refreshes_the_login_by_itself(page, server):
    log_in(page)

    for question in ("one", "two"):  # twice: the second needs the new refresh token
        server.tokens.clear()
        ask(page, question)

    assert shown(page) == ["one", "Answer to: one", "two", "Answer to: two"]
    assert server.questions == [("one", None), ("two", "chat-1")]
    assert server.given_out == 3


def test_a_click_during_a_refresh_does_not_lose_the_new_token(page, server):
    # Streamlit then stops the script at its next access to st.session_state.
    scriptrunner = importlib.import_module("streamlit.runtime.scriptrunner")

    def click_something() -> None:
        requests_of_the_page = scriptrunner.get_script_run_ctx().script_requests
        requests_of_the_page.request_rerun(scriptrunner.RerunData())

    log_in(page)
    server.tokens.clear()
    server.during_refresh = click_something
    ask(page, "one")
    server.during_refresh = lambda: None
    server.tokens.clear()
    ask(page, "two")

    assert not page.info  # still logged in
    assert shown(page)[-1] == "Answer to: two"


def test_a_failed_refresh_does_not_end_the_login(page, server):
    log_in(page)
    server.tokens.clear()
    server.refresh_status = 503
    ask(page, "one")

    assert "Máy chủ đang bận" in page.error[0].value

    server.refresh_status = 200
    ask(page, "two")

    assert shown(page)[-1] == "Answer to: two"


def test_someone_else_never_sees_the_last_chat(page, server):
    log_in(page)
    ask(page, "my salary is 10")
    server.end_login()
    ask(page, "can I get a loan?")

    log_in(page, "binh@example.com")
    ask(page, "hello")

    assert shown(page) == ["hello", "Answer to: hello"]
    assert server.questions == [("my salary is 10", None), ("hello", None)]


def test_logging_out_ends_the_login_and_clears_the_chat(page, server):
    log_in(page)
    ask(page, "one")
    click(page, "Đăng xuất")

    assert not server.tokens
    assert not page.chat_input

    log_in(page)

    assert shown(page) == []


def test_only_admins_can_ingest(page):
    log_in(page)
    click(page, "Nạp tài liệu")

    assert [item.value for item in page.error] == ["Chỉ quản trị viên mới được làm việc này."]
