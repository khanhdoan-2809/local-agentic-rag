from __future__ import annotations

import os
import re
import time
import uuid

import requests
import streamlit as st

API_URL = os.getenv("API_URL", "http://localhost:8000").rstrip("/")

# A bit longer than the API's REQUEST_TIMEOUT_SECONDS (180), so the UI shows
# the API's own 504 instead of giving up first.
TIMEOUT_SECONDS = int(os.getenv("UI_TIMEOUT_SECONDS", "200"))

# How often to ask the API whether an ingest job has finished.
JOB_POLL_SECONDS = 1

# The agent cites chunks as [[chunk_id]]; the page shows them as [1], [2], ...
CITATION = re.compile(r"\[\[([A-Za-z0-9_-]+)\]\]")

# The page is in Vietnamese. Logs and the API stay in English.
ERROR_MESSAGES = {
    401: "Email hoặc mật khẩu không đúng.",
    403: "Chỉ quản trị viên mới được làm việc này.",
    429: "Quá nhiều yêu cầu. Vui lòng thử lại sau {retry_after} giây.",
    503: "Máy chủ đang bận. Vui lòng thử lại sau {retry_after} giây.",
    504: "Câu trả lời mất quá nhiều thời gian nên API đã dừng. Hãy thử câu hỏi ngắn hơn.",
}

PASSWORD_RULE = "Từ 15 đến 128 ký tự, không chứa email của bạn."

# Agent activity names -> Vietnamese labels.
ACTIVITY_LABELS = {
    "search_documents": "Tìm kiếm tài liệu",
    "answer_cache_hit": "Lấy câu trả lời từ bộ nhớ đệm",
    "small_talk": "Trả lời trực tiếp, không cần tìm kiếm",
    "empty_index": "Chưa có tài liệu nào được nạp",
    "duplicate_search_skipped": "Bỏ qua tìm kiếm trùng lặp",
    "limit_reached": "Đã đạt giới hạn số lần tìm kiếm",
    "invalid_tool_request": "Yêu cầu tìm kiếm không hợp lệ",
    "asked_user": "Hỏi lại bạn",
    "user_replied": "Tiếp tục với câu trả lời của bạn",
}


def call_api(method: str, path: str, json: dict | None = None) -> dict:
    """
    Call the API and return a small result dict for the page:
    ok, status, data, error, request_id, seconds.
    """

    request_id = f"ui-{uuid.uuid4().hex[:12]}"
    tokens = st.session_state.tokens
    started = time.perf_counter()

    try:
        response = _send(method, path, json, request_id, tokens)

        # The access token lasts 15 minutes. The API refused the request before
        # doing anything, so it is safe to send it again.
        if response.status_code == 401 and tokens:
            refreshed = _refresh(tokens, request_id)
            response = (
                _send(method, path, json, request_id, tokens) if refreshed.ok else refreshed
            )

    except requests.Timeout:
        return _failure(
            request_id, started, f"API không phản hồi sau {TIMEOUT_SECONDS} giây."
        )

    except requests.ConnectionError:
        return _failure(request_id, started, f"Không kết nối được API tại {API_URL}.")

    # The login ended (too old, or the account was disabled): ask again.
    if response.status_code == 401 and tokens:
        st.session_state.tokens = None
        st.session_state.login_ended = True
        st.rerun()

    request_id = response.headers.get("X-Request-ID", request_id)
    seconds = time.perf_counter() - started

    if response.ok:
        return {
            "ok": True,
            "status": response.status_code,
            "data": response.json() if response.content else None,
            "error": None,
            "request_id": request_id,
            "seconds": seconds,
        }

    template = ERROR_MESSAGES.get(response.status_code)

    if template:
        error = template.format(retry_after=response.headers.get("Retry-After", "vài"))
    else:
        error = f"Lỗi API {response.status_code}: {_detail(response)}"

    return {
        "ok": False,
        "status": response.status_code,
        "data": None,
        "error": error,
        "request_id": request_id,
        "seconds": seconds,
    }


def _send(
    method: str, path: str, json: dict | None, request_id: str, tokens: dict | None = None
) -> requests.Response:
    headers = {"X-Request-ID": request_id} | _browser_headers()

    if tokens:
        headers["Authorization"] = f"Bearer {tokens['access_token']}"

    return requests.request(
        method,
        f"{API_URL}{path}",
        json=json,
        headers=headers,
        timeout=TIMEOUT_SECONDS,
    )


def _browser_headers() -> dict:
    """The API limits logins per address, and lists each login's address and browser."""

    names = ("X-Forwarded-For", "User-Agent")
    return {name: value for name in names if (value := st.context.headers.get(name))}


def _refresh(tokens: dict, request_id: str) -> requests.Response:
    """Trade the refresh token for a new pair. It works once."""

    response = _send(
        "POST",
        "/api/v1/auth/refresh",
        {"refresh_token": tokens["refresh_token"]},
        request_id,
    )

    if response.ok:
        # Change the dict itself. After a click, Streamlit stops the script at the
        # next `st.session_state.x = ...`, BEFORE saving: the new token would be
        # lost, and using the old one again ends the login.
        tokens.update(response.json())

    return response


def _failure(request_id: str, started: float, error: str) -> dict:
    return {
        "ok": False,
        "status": None,
        "data": None,
        "error": error,
        "request_id": request_id,
        "seconds": time.perf_counter() - started,
    }


def _detail(response: requests.Response) -> str:
    try:
        return str(response.json().get("detail", response.text))
    except ValueError:
        return response.text[:200]


def number_citations(answer: str, sources: list[dict]) -> str:
    """Replace [[chunk_id]] with [n], where n is the source's place in the Sources list."""

    numbers = {source["chunk_id"]: number for number, source in enumerate(sources, start=1)}

    def replace(match: re.Match) -> str:
        number = numbers.get(match.group(1))
        return f"[{number}]" if number else match.group(0)

    return CITATION.sub(replace, answer)


def show_answer(message: dict) -> None:
    """Draw one assistant message: answer, badges, sources, activities."""

    if message.get("error"):
        st.error(message["error"])
        st.caption(f"Mã yêu cầu: `{message['request_id']}`")
        return

    data = message["data"]
    actions = [item["action"] for item in data["activities"]]
    cache_hit = "answer_cache_hit" in actions

    st.markdown(number_citations(data["answer"], data["sources"]))

    if data.get("awaiting_reply"):
        st.info(
            "Trợ lý cần thêm thông tin: tin nhắn tiếp theo là câu trả lời cho câu hỏi này. "
            "Muốn hỏi việc khác, hãy bấm \"Cuộc trò chuyện mới\"."
        )

    badges = [
        "Từ bộ nhớ đệm" if cache_hit else "Câu trả lời mới",
        f"{message['seconds']:.1f} giây",
        f"{actions.count('search_documents')} lần tìm kiếm",
        f"{len(data['sources'])} nguồn",
    ]
    st.caption(" · ".join(badges) + f" · Mã yêu cầu: `{message['request_id']}`")

    if data["sources"]:
        with st.expander(f"Nguồn tham khảo ({len(data['sources'])})"):
            for number, source in enumerate(data["sources"], start=1):
                page = f", trang {source['page']}" if source.get("page") else ""
                st.markdown(
                    f"[{number}] **{source['source']}**{page} (điểm {source['score']:.3f})"
                )

    with st.expander("Các bước xử lý"):
        for item in data["activities"]:
            label = ACTIVITY_LABELS.get(item["action"], item["action"])
            query = f" `{item['query']}`" if item.get("query") else ""
            count = (
                f" ({item['result_count']} kết quả)"
                if item.get("result_count") is not None
                else ""
            )
            st.markdown(f"- {label}{query}{count}")


def ingest_and_wait(path: str, json: dict | None = None) -> dict:
    """
    Start an ingest job, then ask about it until it finishes.

    `path` is what starts it: POST /api/v1/ingest, or the retry of a failed job.
    The API answers at once (202 + a job ID); the indexing itself runs in the
    API's ingest worker.
    """

    started = time.perf_counter()
    submitted = call_api("POST", path, json=json)

    if not submitted["ok"]:
        return submitted

    job_id = submitted["data"]["id"]

    while time.perf_counter() - started < TIMEOUT_SECONDS:
        result = call_api("GET", f"/api/v1/jobs/{job_id}")

        if not result["ok"] or result["data"]["status"] in ("done", "failed"):
            return result

        time.sleep(JOB_POLL_SECONDS)

    return _failure(
        submitted["request_id"],
        started,
        f"Việc nạp tài liệu vẫn chưa xong sau {TIMEOUT_SECONDS} giây (mã việc {job_id}).",
    )


def show_ingest_result(result: dict) -> None:
    if result["ok"] and result["data"]["status"] == "done":
        data = result["data"]["result"]
        st.success(
            f"{data['files']} tệp, {data['chunks']} đoạn "
            f"(tổng cộng {data['indexed_chunks_total']})"
        )
    elif result["ok"]:
        st.error(f"Nạp tài liệu thất bại: {result['data']['error']}")
    else:
        st.error(result["error"])

    st.caption(f"Mã yêu cầu: `{result['request_id']}`")


def time_ago(timestamp: float) -> str:
    """Not a clock time: this server's time zone is not the reader's."""

    minutes = int((time.time() - timestamp) / 60)

    if minutes < 1:
        return "vừa xong"
    if minutes < 60:
        return f"{minutes} phút trước"
    if minutes < 24 * 60:
        return f"{minutes // 60} giờ trước"
    return f"{minutes // (24 * 60)} ngày trước"


def failed_jobs() -> None:
    """The ingest jobs that failed, each with a retry button. For admins only."""

    listed = call_api("GET", "/api/v1/failed-jobs")
    retried = st.session_state.pop("retried", None)

    if retried:
        show_ingest_result(retried)

    if not listed["ok"]:
        st.caption(f"Không xem được các lần nạp bị lỗi: {listed['error']}")
        return

    jobs = listed["data"]["jobs"]

    if not jobs:
        return

    with st.expander(f"Lần nạp bị lỗi ({len(jobs)})"):
        for job in jobs:
            whole_folder = job["relative_path"] == "."
            st.text("Cả thư mục data/documents" if whole_folder else job["relative_path"])
            st.caption(f"{time_ago(job['finished_at'])} · {job['error']}")

            if st.button("Thử lại", key=f"retry-{job['id']}", width="stretch"):
                with st.spinner("Đang nạp lại..."):
                    st.session_state.retried = ingest_and_wait(
                        f"/api/v1/failed-jobs/{job['id']}/retry"
                    )
                st.rerun()  # the list has changed


def clear_chat() -> None:
    st.session_state.messages = []
    st.session_state.session_id = None


def login_form() -> None:
    st.title("Trợ lý Khoản vay")

    if st.session_state.login_ended:
        st.info("Phiên đăng nhập đã kết thúc. Hãy đăng nhập lại để tiếp tục.")

    with st.form("login"):
        email = st.text_input("Email", autocomplete="username")
        password = st.text_input("Mật khẩu", type="password", autocomplete="current-password")
        submitted = st.form_submit_button("Đăng nhập", width="stretch")

    problem = st.empty()
    new_password_with_code()

    if not submitted:
        return

    if not email.strip() or not password:
        problem.error("Hãy nhập email và mật khẩu.")
        return

    result = call_api(
        "POST", "/api/v1/auth/login", json={"email": email, "password": password}
    )

    if not result["ok"]:
        problem.error(result["error"])
        return

    email = email.strip().casefold()

    # The same person continues their chat. Anyone else starts with an empty page.
    if email != st.session_state.email:
        clear_chat()

    st.session_state.email = email
    st.session_state.tokens = result["data"]
    st.session_state.login_ended = False
    st.session_state.role = None
    st.rerun()


def new_password_with_code() -> None:
    """For a new user, or after a reset: an admin hands out a one-time code."""

    with st.expander("Bạn có mã đặt mật khẩu?"):
        with st.form("password-code"):
            token = st.text_input("Mã từ quản trị viên", key="password-code-token")
            password = st.text_input(
                "Mật khẩu mới",
                type="password",
                autocomplete="new-password",
                help=PASSWORD_RULE,
                key="password-code-new",
            )
            submitted = st.form_submit_button("Đặt mật khẩu", width="stretch")

        if not submitted:
            return

        result = call_api(
            "POST",
            "/api/v1/auth/password-reset",
            json={"token": token.strip(), "new_password": password},
        )
        errors = {401: "Mã không đúng, đã được dùng hoặc đã hết hạn."}
        show_password_result(result, errors, "Đã đặt mật khẩu. Hãy đăng nhập.")


def change_password() -> None:
    with st.expander("Đổi mật khẩu"):
        with st.form("change-password", clear_on_submit=True):
            current = st.text_input(
                "Mật khẩu hiện tại",
                type="password",
                autocomplete="current-password",
                key="change-password-current",
            )
            new = st.text_input(
                "Mật khẩu mới",
                type="password",
                autocomplete="new-password",
                help=PASSWORD_RULE,
                key="change-password-new",
            )
            submitted = st.form_submit_button("Đổi mật khẩu", width="stretch")

        if not submitted:
            return

        result = call_api(
            "POST",
            "/api/v1/users/me/password",
            json={"current_password": current, "new_password": new},
        )
        errors = {400: "Mật khẩu hiện tại không đúng."}
        show_password_result(
            result, errors, "Đã đổi mật khẩu. Các thiết bị khác đã bị đăng xuất."
        )


def show_password_result(result: dict, errors: dict[int, str], done: str) -> None:
    if result["ok"]:
        st.success(done)
    elif result["status"] == 422:
        st.error(f"Mật khẩu mới không hợp lệ. {PASSWORD_RULE}")
    else:
        st.error(errors.get(result["status"], result["error"]))


def role() -> str | None:
    """Asked once per login: a new role ends the login. None if the API can't say."""

    if st.session_state.role is None:
        me = call_api("GET", "/api/v1/users/me")

        if me["ok"]:
            st.session_state.role = me["data"]["role"]

    return st.session_state.role


def sidebar() -> None:
    with st.sidebar:
        st.header("Trợ lý Khoản vay")

        status = call_api("GET", "/api/v1/status")

        if status["ok"]:
            st.success("API đang hoạt động")
            st.caption(
                f"Đã lập chỉ mục {status['data']['indexed_chunks']} đoạn · "
                f"mô hình {status['data']['chat_model']}"
            )
        else:
            st.error(status["error"])

        user_role = role() if status["ok"] else st.session_state.role

        if user_role == "admin":
            if st.button("Nạp tài liệu", width="stretch"):
                with st.spinner("Đang lập chỉ mục thư mục data/documents..."):
                    result = ingest_and_wait("/api/v1/ingest", json={})

                show_ingest_result(result)

            if status["ok"]:
                failed_jobs()

        if st.button("Cuộc trò chuyện mới", width="stretch"):
            clear_chat()
            st.rerun()

        st.divider()
        st.text(st.session_state.email)

        if user_role == "user":  # admins do it in the admin portal
            change_password()

        if st.button("Đăng xuất", width="stretch"):
            clear_chat()
            call_api("POST", "/api/v1/auth/logout")
            st.session_state.tokens = None
            st.rerun()


def main() -> None:
    st.set_page_config(page_title="Trợ lý Khoản vay", page_icon="📄")

    # Streamlit reruns this whole script on every click: keep state here.
    # It stays on this server. The browser never gets the tokens.
    st.session_state.setdefault("tokens", None)
    st.session_state.setdefault("email", "")
    st.session_state.setdefault("login_ended", False)
    st.session_state.setdefault("role", None)
    st.session_state.setdefault("messages", [])
    st.session_state.setdefault("session_id", None)

    if not st.session_state.tokens:
        login_form()
        return

    question = st.chat_input("Đặt câu hỏi về tài liệu, ví dụ: Điều kiện vay vốn là gì?")
    messages = st.session_state.messages

    # Before the sidebar: its API calls can end the login, and then this script.
    if question:
        messages.append({"role": "user", "text": question})

    sidebar()

    st.title("Hỏi đáp về khoản vay")
    st.caption("Câu trả lời dựa trên tài liệu đã nạp, kèm trích dẫn nguồn.")

    for message in messages:
        with st.chat_message(message["role"]):
            if message["role"] == "user":
                st.markdown(message["text"])
            else:
                show_answer(message)

    # A question without an answer is new, or was cut off when the login ended.
    if not messages or messages[-1]["role"] != "user":
        return

    with st.chat_message("assistant"):
        with st.spinner("Đang tìm kiếm và suy nghĩ... (câu trả lời mới có thể mất khoảng một phút)"):
            result = call_api(
                "POST",
                "/api/v1/chat",
                json={"message": messages[-1]["text"], "session_id": st.session_state.session_id},
            )

        if result["ok"]:
            st.session_state.session_id = result["data"]["session_id"]

        message = {"role": "assistant", **result}
        show_answer(message)

    messages.append(message)


main()
