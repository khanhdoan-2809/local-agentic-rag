from __future__ import annotations

import os
import re
import time
import uuid

import requests
import streamlit as st

API_URL = os.getenv("API_URL", "http://localhost:8000").rstrip("/")
API_KEY = os.getenv("UI_API_KEY", "")

# A bit longer than the API's REQUEST_TIMEOUT_SECONDS (180), so the UI shows
# the API's own 504 instead of giving up first.
TIMEOUT_SECONDS = int(os.getenv("UI_TIMEOUT_SECONDS", "200"))

# The agent cites chunks as [[chunk_id]]; the page shows them as [1], [2], ...
CITATION = re.compile(r"\[\[([A-Za-z0-9_-]+)\]\]")

# The page is in Vietnamese. Logs and the API stay in English.
ERROR_MESSAGES = {
    401: "API từ chối khóa của giao diện. Kiểm tra UI_API_KEY có nằm trong API_KEYS.",
    429: "Quá nhiều yêu cầu. Vui lòng thử lại sau {retry_after} giây.",
    504: "Câu trả lời mất quá nhiều thời gian nên API đã dừng. Hãy thử câu hỏi ngắn hơn.",
}

# Agent activity names -> Vietnamese labels.
ACTIVITY_LABELS = {
    "search_documents": "Tìm kiếm tài liệu",
    "answer_cache_hit": "Lấy câu trả lời từ bộ nhớ đệm",
    "small_talk": "Trả lời trực tiếp, không cần tìm kiếm",
    "empty_index": "Chưa có tài liệu nào được nạp",
    "duplicate_search_skipped": "Bỏ qua tìm kiếm trùng lặp",
    "limit_reached": "Đã đạt giới hạn số lần tìm kiếm",
    "invalid_tool_request": "Yêu cầu tìm kiếm không hợp lệ",
}


# The steps of one RAG request, in order, as named in the API's timings_ms.
STEP_LABELS = {
    "embed": "1. Tạo vector cho câu hỏi",
    "dense": "2a. Tìm theo ngữ nghĩa (ChromaDB)",
    "bm25": "2b. Tìm theo từ khóa (BM25)",
    "rerank": "3. Xếp hạng lại (reranker)",
    "context": "4. Tạo ngữ cảnh cho LLM",
    "llm": "5. LLM viết câu trả lời",
}


def format_ms(ms: float) -> str:
    if ms < 0.1:
        return "< 0.1 ms"
    if ms < 1000:
        return f"{ms:.1f} ms"
    return f"{ms / 1000:.1f} giây"


def call_api(method: str, path: str, json: dict | None = None) -> dict:
    """
    Call the API and return a small result dict for the page:
    ok, status, data, error, request_id, seconds.
    """

    request_id = f"ui-{uuid.uuid4().hex[:12]}"
    headers = {"X-Request-ID": request_id}

    if API_KEY:
        headers["X-API-Key"] = API_KEY

    started = time.perf_counter()

    try:
        response = requests.request(
            method,
            f"{API_URL}{path}",
            json=json,
            headers=headers,
            timeout=TIMEOUT_SECONDS,
        )

    except requests.Timeout:
        return _failure(
            request_id, started, f"API không phản hồi sau {TIMEOUT_SECONDS} giây."
        )

    except requests.ConnectionError:
        return _failure(request_id, started, f"Không kết nối được API tại {API_URL}.")

    request_id = response.headers.get("X-Request-ID", request_id)
    seconds = time.perf_counter() - started

    if response.ok:
        return {
            "ok": True,
            "status": response.status_code,
            "data": response.json(),
            "error": None,
            "request_id": request_id,
            "seconds": seconds,
        }

    template = ERROR_MESSAGES.get(response.status_code)

    if template:
        error = template.format(retry_after=response.headers.get("Retry-After", "?"))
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

    show_timings(data.get("timings_ms") or {}, message["seconds"] * 1000)


def show_timings(timings: dict[str, float], total_ms: float) -> None:
    """Time per RAG step, so you can see which step is slow."""

    with st.expander("Thời gian từng bước"):
        if not timings:
            st.markdown("Không chạy bước nào (trả lời từ bộ nhớ đệm hoặc câu chào).")
            return

        rows = [
            (label, timings[step])
            for step, label in STEP_LABELS.items()
            if step in timings
        ]
        # Network, cache lookups, citation checks...: total minus the measured steps.
        other_ms = total_ms - sum(timings.values())
        if other_ms > 0:
            rows.append(("Khác (mạng, kiểm tra trích dẫn, ...)", other_ms))

        lines = ["| Bước | Thời gian | % tổng |", "|---|---:|---:|"]
        for label, ms in rows:
            share = ms / total_ms * 100 if total_ms else 0
            lines.append(f"| {label} | {format_ms(ms)} | {share:.1f}% |")
        lines.append(f"| **Tổng** | **{format_ms(total_ms)}** | 100% |")

        st.markdown("\n".join(lines))


def sidebar() -> None:
    with st.sidebar:
        st.header("Trợ lý Khoản vay")

        health = call_api("GET", "/health")

        if health["ok"]:
            st.success("API đang hoạt động")
            st.caption(
                f"Đã lập chỉ mục {health['data']['indexed_chunks']} đoạn · "
                f"mô hình {health['data']['chat_model']}"
            )
        else:
            st.error(health["error"])

        if not API_KEY:
            st.warning("UI_API_KEY đang trống: chỉ hoạt động khi API tắt xác thực.")

        if st.button("Nạp tài liệu", width="stretch"):
            with st.spinner("Đang lập chỉ mục thư mục data/documents..."):
                result = call_api("POST", "/api/ingest", json={})

            if result["ok"]:
                data = result["data"]
                st.success(
                    f"{data['files']} tệp, {data['chunks']} đoạn "
                    f"(tổng cộng {data['indexed_chunks_total']})"
                )
            else:
                st.error(result["error"])

            st.caption(f"Mã yêu cầu: `{result['request_id']}`")

        if st.button("Cuộc trò chuyện mới", width="stretch"):
            st.session_state.messages = []
            st.session_state.session_id = None
            st.rerun()


def main() -> None:
    st.set_page_config(page_title="Trợ lý Khoản vay", page_icon="📄")

    # Streamlit reruns this whole script on every click: keep state here.
    st.session_state.setdefault("messages", [])
    st.session_state.setdefault("session_id", None)

    sidebar()

    st.title("Hỏi đáp về khoản vay")
    st.caption("Câu trả lời dựa trên tài liệu đã nạp, kèm trích dẫn nguồn.")

    for message in st.session_state.messages:
        with st.chat_message(message["role"]):
            if message["role"] == "user":
                st.markdown(message["text"])
            else:
                show_answer(message)

    question = st.chat_input("Đặt câu hỏi về tài liệu, ví dụ: Điều kiện vay vốn là gì?")

    if not question:
        return

    st.session_state.messages.append({"role": "user", "text": question})

    with st.chat_message("user"):
        st.markdown(question)

    with st.chat_message("assistant"):
        with st.spinner("Đang tìm kiếm và suy nghĩ... (câu trả lời mới có thể mất khoảng một phút)"):
            result = call_api(
                "POST",
                "/api/chat",
                json={"message": question, "session_id": st.session_state.session_id},
            )

        if result["ok"]:
            st.session_state.session_id = result["data"]["session_id"]

        message = {"role": "assistant", **result}
        show_answer(message)

    st.session_state.messages.append(message)


main()
