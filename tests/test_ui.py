"""The Streamlit page, against a scripted API.

Needs the `ui` extra. Without it they are skipped, or FAIL if `CI` is set.
"""

from __future__ import annotations

import importlib
import json as jsonlib
import os
import time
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
        self.failed: list[dict] | None = None  # None: the caller is not an admin
        self.password_status = 204
        self.passwords: list[dict] = []
        self.headers: dict[str, str] = {}
        self.failed_status = 200
        self.retry_status = 202
        self.retried_job: dict = {}
        self.paths: list[str] = []
        self.extra: dict[str, Any] = {}  # more fields of the chat response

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

    def failed_jobs(self, method: str, path: str) -> Any:
        if self.failed is None:
            return reply(403, {"detail": "You don't have permission to do this"})

        if method == "GET":
            return reply(self.failed_status, {"jobs": self.failed})

        if self.retry_status == 202:
            job_id = path.split("/")[-2]
            self.failed = [job for job in self.failed if job["id"] != job_id]

        return reply(self.retry_status, {"id": "new-job"})

    def new_password(self, body: dict) -> Any:
        self.passwords.append(body)
        return reply(self.password_status, None if self.password_status == 204 else {})

    def request(self, method: str, url: str, json: Any = None, headers=None, timeout=None) -> Any:
        if self.down:
            raise requests.ConnectionError

        path = url.removeprefix("http://localhost:8000")
        self.paths.append(path)
        self.headers = headers or {}
        token = self.headers.get("Authorization", "").removeprefix("Bearer ")

        if path == "/api/v1/auth/password-reset":
            return self.new_password(json)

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

        pages = {
            "/api/v1/status": {"indexed_chunks": 1, "chat_model": "test"},
            "/api/v1/users/me": {"role": "user" if self.failed is None else "admin"},
            "/api/v1/jobs/new-job": self.retried_job,
        }

        if path in pages:
            return reply(200, pages[path])

        if path == "/api/v1/users/me/password":
            return self.new_password(json)

        if path.startswith("/api/v1/failed-jobs"):
            return self.failed_jobs(method, path)

        assert path == "/api/v1/chat"
        self.questions.append((json["message"], json["session_id"]))
        body = {"answer": f"Answer to: {json['message']}", "session_id": "chat-1"}
        return reply(200, {**body, "sources": [], "activities": [], **self.extra})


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


def fill(page: Any, label: str, text: str) -> None:
    next(field for field in page.text_input if field.label == label).input(text)


def log_in(page: Any, email: str = "an@example.com", password: str = "right") -> None:
    fill(page, "Email", email)
    fill(page, "Mật khẩu", password)
    click(page, "Đăng nhập")


def ask(page: Any, question: str) -> None:
    page.chat_input[0].set_value(question).run()
    assert not page.exception


def shown(page: Any) -> list[str]:
    return [message.markdown[0].value for message in page.chat_message if message.markdown]


def test_nobody_can_chat_before_logging_in(page):
    assert "Email" in [field.label for field in page.text_input]
    assert not page.chat_input


def test_a_code_from_an_admin_sets_the_password(page, server):
    fill(page, "Mã từ quản trị viên", " the-code ")
    fill(page, "Mật khẩu mới", "correct horse battery")
    click(page, "Đặt mật khẩu")

    assert server.passwords == [{"token": "the-code", "new_password": "correct horse battery"}]
    assert [item.value for item in page.success] == ["Đã đặt mật khẩu. Hãy đăng nhập."]


@pytest.mark.parametrize(
    ("status", "error"), [(401, "Mã không đúng"), (422, "Từ 15 đến 128 ký tự")]
)
def test_a_refused_code_says_why(page, server, status, error):
    server.password_status = status
    click(page, "Đặt mật khẩu")

    assert error in page.error[0].value


def test_users_change_their_password(page, server):
    log_in(page)
    fill(page, "Mật khẩu hiện tại", "right")
    fill(page, "Mật khẩu mới", "correct horse battery")
    click(page, "Đổi mật khẩu")

    assert server.passwords == [
        {"current_password": "right", "new_password": "correct horse battery"}
    ]
    assert "Đã đổi mật khẩu" in page.sidebar.success[1].value

    server.password_status = 400
    click(page, "Đổi mật khẩu")

    assert [item.value for item in page.error] == ["Mật khẩu hiện tại không đúng."]


def test_admins_change_it_in_the_portal(page, server):
    server.failed = []
    log_in(page)

    assert not page.text_input


def test_the_api_learns_the_address_and_browser(page, server, monkeypatch):
    streamlit = importlib.import_module("streamlit")
    browser = {"X-Forwarded-For": "203.0.113.7", "User-Agent": "Firefox"}
    others = {"Cookie": "secret", "Host": "chat.example.com"}
    monkeypatch.setattr(type(streamlit.context), "headers", browser | others)
    log_in(page)

    assert browser.items() <= server.headers.items()
    assert not others.keys() & server.headers.keys()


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


def test_a_question_from_the_assistant_says_that_it_waits(page, server):
    log_in(page)
    server.extra = {"answer": "Bạn là cá nhân hay tổ chức?", "awaiting_reply": True}
    ask(page, "one")

    assert "tin nhắn tiếp theo là câu trả lời" in page.info[0].value

    server.extra = {}
    ask(page, "Cá nhân")

    assert server.questions[-1] == ("Cá nhân", "chat-1")


@pytest.mark.parametrize("failed", [None, []], ids=["user", "admin"])
def test_a_question_cut_off_by_the_end_of_the_login_is_answered_after_it(page, server, failed):
    server.failed = failed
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


@pytest.mark.parametrize("failed", [None, []], ids=["user", "admin"])
def test_a_click_during_a_refresh_does_not_lose_the_new_token(page, server, failed):
    # Streamlit then stops the script at its next access to st.session_state.
    scriptrunner = importlib.import_module("streamlit.runtime.scriptrunner")

    def click_something() -> None:
        requests_of_the_page = scriptrunner.get_script_run_ctx().script_requests
        requests_of_the_page.request_rerun(scriptrunner.RerunData())

    server.failed = failed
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


@pytest.mark.parametrize(("failed", "shown"), [(None, False), ([], True)], ids=["user", "admin"])
def test_only_admins_can_ingest(page, server, failed, shown):
    server.failed = failed
    log_in(page)

    assert ("Nạp tài liệu" in [button.label for button in page.button]) is shown


def failed_job(job_id: str, path: str = ".", seconds_ago: float = 0) -> dict:
    return {
        "id": job_id,
        "relative_path": path,
        "error": f"Ingest failed (job_id={job_id})",
        "finished_at": time.time() - seconds_ago,
    }


def sidebar_texts(page: Any) -> list[str]:
    return [item.value for item in (*page.sidebar.text, *page.sidebar.caption)]


def test_admins_see_the_failed_jobs(page, server):
    server.failed = [
        failed_job("a"),
        failed_job("b", "loan_*policy*.pdf", 5 * 60),
        failed_job("c", seconds_ago=3 * 3600),
        failed_job("d", seconds_ago=50 * 3600),
    ]
    log_in(page)

    texts = sidebar_texts(page)
    assert [item.label for item in page.sidebar.expander] == ["Lần nạp bị lỗi (4)"]
    assert texts.count("Cả thư mục data/documents") == 3
    assert "loan_*policy*.pdf" in texts
    for age, job_id in [
        ("vừa xong", "a"), ("5 phút trước", "b"), ("3 giờ trước", "c"), ("2 ngày trước", "d")
    ]:
        assert f"{age} · Ingest failed (job_id={job_id})" in texts


def test_no_failed_jobs_no_list(page, server):
    server.failed = []
    log_in(page)

    assert not page.sidebar.expander


def test_other_users_see_no_failed_jobs_and_the_page_asks_the_role_once(page, server):
    log_in(page)
    ask(page, "one")
    ask(page, "two")

    assert [item.label for item in page.sidebar.expander] == ["Đổi mật khẩu"]
    assert not page.error
    assert "/api/v1/failed-jobs" not in server.paths
    assert server.paths.count("/api/v1/users/me") == 1


def test_the_next_person_to_log_in_may_be_an_admin(page, server):
    log_in(page)
    click(page, "Đăng xuất")
    server.failed = [failed_job("a")]
    log_in(page, "admin@example.com")

    assert page.sidebar.expander


def test_retrying_a_failed_job_waits_for_it_and_updates_the_list(page, server):
    server.failed = [failed_job("a"), failed_job("b", "loan.pdf")]
    result = {"files": 1, "chunks": 7, "indexed_chunks_total": 42}
    server.retried_job = {"id": "new-job", "status": "done", "result": result}
    log_in(page)

    page.button(key="retry-b").click().run()

    assert not page.exception
    assert "/api/v1/failed-jobs/b/retry" in server.paths
    assert "1 tệp, 7 đoạn (tổng cộng 42)" in [item.value for item in page.sidebar.success]
    assert [item.label for item in page.sidebar.expander] == ["Lần nạp bị lỗi (1)"]
    assert "loan.pdf" not in sidebar_texts(page)

    ask(page, "one")  # the outcome is shown once

    assert "1 tệp, 7 đoạn (tổng cộng 42)" not in [item.value for item in page.sidebar.success]


def test_a_retry_that_fails_again_says_why(page, server):
    server.failed = [failed_job("a", "gone.pdf")]
    error = "Document path was not found"
    server.retried_job = {"id": "new-job", "status": "failed", "error": error}
    log_in(page)
    click(page, "Thử lại")

    assert [item.value for item in page.error] == [f"Nạp tài liệu thất bại: {error}"]


def test_a_retry_refused_by_a_full_queue_keeps_the_job_on_the_list(page, server):
    server.failed = [failed_job("a")]
    server.retry_status = 503
    log_in(page)
    click(page, "Thử lại")

    assert "Máy chủ đang bận" in page.error[0].value
    assert page.sidebar.expander


def test_chat_works_when_the_failed_jobs_cannot_be_read(page, server):
    server.failed, server.failed_status = [failed_job("a")], 503
    log_in(page)
    ask(page, "one")

    assert any("Không xem được các lần nạp bị lỗi" in text for text in sidebar_texts(page))
    assert shown(page) == ["one", "Answer to: one"]
