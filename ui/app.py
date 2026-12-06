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

ERROR_MESSAGES = {
    401: "The API rejected the UI's key. Check UI_API_KEY matches a key in API_KEYS.",
    429: "Too many requests. Try again in {retry_after} s.",
    504: "The answer took too long and the API stopped it. Try a shorter question.",
}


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
        return _failure(request_id, started, f"No answer from the API after {TIMEOUT_SECONDS} s.")

    except requests.ConnectionError:
        return _failure(request_id, started, f"Cannot reach the API at {API_URL}.")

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
        error = f"API error {response.status_code}: {_detail(response)}"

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
        st.caption(f"Request ID: `{message['request_id']}`")
        return

    data = message["data"]
    actions = [item["action"] for item in data["activities"]]
    cache_hit = "answer_cache_hit" in actions

    st.markdown(number_citations(data["answer"], data["sources"]))

    badges = [
        "Cache hit" if cache_hit else "Fresh answer",
        f"{message['seconds']:.1f} s",
        f"{actions.count('search_documents')} searches",
        f"{len(data['sources'])} sources",
    ]
    st.caption(" · ".join(badges) + f" · Request ID: `{message['request_id']}`")

    if data["sources"]:
        with st.expander(f"Sources ({len(data['sources'])})"):
            for number, source in enumerate(data["sources"], start=1):
                page = f", page {source['page']}" if source.get("page") else ""
                st.markdown(f"[{number}] **{source['source']}**{page} (score {source['score']:.3f})")

    with st.expander("Activities"):
        for item in data["activities"]:
            query = f" `{item['query']}`" if item.get("query") else ""
            count = f" ({item['result_count']} results)" if item.get("result_count") is not None else ""
            st.markdown(f"- {item['action']}{query}{count}")


def sidebar() -> None:
    with st.sidebar:
        st.header("Local Agentic RAG")

        health = call_api("GET", "/health")

        if health["ok"]:
            st.success("API is up")
            st.caption(
                f"{health['data']['indexed_chunks']} chunks indexed · "
                f"model {health['data']['chat_model']}"
            )
        else:
            st.error(health["error"])

        if not API_KEY:
            st.warning("UI_API_KEY is empty: works only if API auth is off.")

        if st.button("Ingest documents", width="stretch"):
            with st.spinner("Indexing data/documents..."):
                result = call_api("POST", "/api/ingest", json={})

            if result["ok"]:
                data = result["data"]
                st.success(
                    f"{data['files']} files, {data['chunks']} chunks "
                    f"({data['indexed_chunks_total']} total)"
                )
            else:
                st.error(result["error"])

            st.caption(f"Request ID: `{result['request_id']}`")

        if st.button("New conversation", width="stretch"):
            st.session_state.messages = []
            st.session_state.session_id = None
            st.rerun()


def main() -> None:
    st.set_page_config(page_title="Local Agentic RAG", page_icon="📄")

    # Streamlit reruns this whole script on every click: keep state here.
    st.session_state.setdefault("messages", [])
    st.session_state.setdefault("session_id", None)

    sidebar()

    st.title("Ask your documents")

    for message in st.session_state.messages:
        with st.chat_message(message["role"]):
            if message["role"] == "user":
                st.markdown(message["text"])
            else:
                show_answer(message)

    question = st.chat_input("Ask a question about your documents")

    if not question:
        return

    st.session_state.messages.append({"role": "user", "text": question})

    with st.chat_message("user"):
        st.markdown(question)

    with st.chat_message("assistant"):
        with st.spinner("Searching and thinking... (a fresh answer can take a minute)"):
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