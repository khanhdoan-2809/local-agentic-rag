"""Usage: what one chat costs, one row per chat, and the daily totals for admins."""

from __future__ import annotations

import json
import logging
import uuid
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from accounts_database import add_user, bearer, read, run
from fakes import FakeCache, ScriptedLLM, answer, cite_first_evidence, search_call

from rag_assistant.usage import LLMUsage, UsageLog, count_into, current_usage
from rag_shared.db import create_db_engine

USAGE = "/api/v1/admin/usage"
QUESTION = {"message": "What is the max loan-to-value?"}


def tokens(prompt: int, completion: int) -> SimpleNamespace:
    return SimpleNamespace(prompt_tokens=prompt, completion_tokens=completion)


class CountingLLM(ScriptedLLM):
    """Reports 100 + 10 tokens for the first call, 200 + 20 for the second, and so on."""

    def complete(self, messages, tools=None):
        response = super().complete(messages, tools)
        n = len(self.calls)
        response.usage = tokens(100 * n, 10 * n)
        return response


# --- Adding up ---


def test_tokens_are_unknown_until_a_call_reports_them():
    usage = LLMUsage()
    assert (usage.calls, usage.input_tokens, usage.output_tokens) == (0, 0, 0)

    usage.start_call()
    usage.add_tokens(None)
    assert (usage.calls, usage.input_tokens, usage.output_tokens) == (1, None, None)

    usage.start_call()
    usage.add_tokens(tokens(5, 1))
    assert (usage.calls, usage.input_tokens, usage.output_tokens) == (2, 5, 1)


def test_each_chat_has_its_own_count():
    outer, inner = LLMUsage(), LLMUsage()

    with count_into(outer):
        with count_into(inner):
            current_usage().start_call()
        current_usage()

    current_usage().start_call()  # outside a chat: counted for nobody

    assert (outer.calls, inner.calls) == (0, 1)


def test_a_lost_row_is_only_a_warning(caplog):
    log = UsageLog(create_db_engine("postgresql://rag_chat:x@127.0.0.1:9/rag"))

    log.record(uuid.uuid4(), "test-model", "ok", LLMUsage())

    assert "Usage not recorded" in caplog.text


# --- One row per chat ---


@pytest.fixture
def chat(chat_client, indexed_app, chat_db):
    """chat(llm): ask one question over HTTP, with usage rows going to the database."""

    indexed_app.usage_log = UsageLog(chat_db)
    headers = bearer(chat_client)

    def ask(llm: ScriptedLLM | None = None, **body: str):
        if llm is not None:
            indexed_app.agent.llm = llm
        return chat_client.post("/api/v1/chat", json={**QUESTION, **body}, headers=headers)

    return ask


def rows(owner) -> list[dict]:
    return read(owner, "SELECT * FROM usage_events ORDER BY created_at")


@pytest.mark.integration
def test_a_chat_with_two_llm_calls_records_the_sum(chat, owner, admin_account):
    llm = CountingLLM([search_call("ratio"), cite_first_evidence("80% [[{chunk_id}]]")])

    assert chat(llm).status_code == 200

    [row] = rows(owner)
    assert row["user_id"] == admin_account
    assert (row["model"], row["outcome"], row["cache_hit"]) == ("test-model", "ok", False)
    assert (row["llm_calls"], row["input_tokens"], row["output_tokens"]) == (2, 300, 30)
    # Neither the question nor the answer.
    assert "loan" not in json.dumps(row, default=str)
    assert "80%" not in json.dumps(row, default=str)


@pytest.mark.integration
def test_a_cache_hit_records_no_calls(chat, owner, indexed_app):
    indexed_app.agent.answer_cache = FakeCache()
    chat(CountingLLM([cite_first_evidence("80% [[{chunk_id}]]")]))

    assert chat(CountingLLM([])).status_code == 200

    hit = rows(owner)[1]
    assert (hit["cache_hit"], hit["llm_calls"]) == (True, 0)
    assert (hit["input_tokens"], hit["output_tokens"]) == (0, 0)


class FailingLLM(CountingLLM):
    def __init__(self, error: Exception) -> None:
        super().__init__([search_call("ratio")])
        self.error = error

    def complete(self, messages, tools=None):
        if self.steps:
            return super().complete(messages, tools)
        raise self.error


@pytest.mark.integration
@pytest.mark.parametrize(
    ("error", "status", "outcome"),
    [(TimeoutError("slow"), 504, "timeout"), (RuntimeError("down"), 502, "error")],
)
def test_a_failed_chat_records_what_it_used(chat, owner, error, status, outcome):
    assert chat(FailingLLM(error)).status_code == status

    [row] = rows(owner)
    assert (row["outcome"], row["llm_calls"], row["input_tokens"]) == (outcome, 2, 100)


@pytest.mark.integration
def test_an_empty_question_is_a_rejected_chat(chat, owner):
    assert chat(message="   ").status_code == 400

    [row] = rows(owner)
    assert (row["outcome"], row["llm_calls"], row["input_tokens"]) == ("rejected", 0, 0)


@pytest.mark.integration
def test_a_failed_usage_write_does_not_fail_the_chat(chat, owner, caplog):
    caplog.set_level(logging.WARNING)
    run(owner, "DROP TABLE usage_events")

    response = chat(CountingLLM([cite_first_evidence("80% [[{chunk_id}]]")]))

    assert response.status_code == 200
    assert "Usage not recorded" in caplog.text


@pytest.mark.integration
def test_a_model_that_reports_nothing_leaves_the_tokens_empty(chat, owner):
    chat(ScriptedLLM([answer("I don't know")]))

    [row] = rows(owner)
    assert (row["llm_calls"], row["input_tokens"], row["output_tokens"]) == (1, None, None)


# --- GET /admin/usage ---


def add_event(owner, user_id, when: str, outcome: str = "ok", input_tokens: int | None = 10):
    run(
        owner,
        "INSERT INTO usage_events (id, created_at, user_id, model, outcome, cache_hit, "
        "llm_calls, input_tokens, output_tokens) "
        "VALUES (gen_random_uuid(), :when, :u, 'm', :o, false, 1, :i, 1)",
        when=when, u=user_id, o=outcome, i=input_tokens,
    )


@pytest.mark.integration
def test_daily_totals(admin, owner, admin_account):
    binh = add_user(owner, email="binh@example.com")
    add_event(owner, admin_account, "2026-12-01T00:00:00Z")
    add_event(owner, binh, "2026-12-01T23:59:59Z", outcome="error", input_tokens=None)
    add_event(owner, binh, "2026-12-03T00:30:00+07:00")  # still the 2nd in UTC
    add_event(owner, binh, "2026-12-04T00:00:00Z")  # after the range

    def usage(**query) -> dict:
        response = admin.get(USAGE, params={"from": "2026-12-01", "to": "2026-12-03", **query})
        assert response.status_code == 200, response.text
        return response.json()

    body = usage()
    assert [(day["day"], day["chats"]) for day in body["days"]] == [
        ("2026-12-01", 2), ("2026-12-02", 1), ("2026-12-03", 0),
    ]
    assert body["total"] == {
        "chats": 3, "failed_chats": 1, "cache_hits": 0, "llm_calls": 3,
        "input_tokens": 20, "output_tokens": 3, "chats_without_token_count": 1,
    }
    assert usage(user_id=str(binh))["total"]["chats"] == 2


@pytest.mark.integration
def test_usage_defaults_to_the_last_30_days(admin):
    today = datetime.now(timezone.utc).date()

    days = admin.get(USAGE).json()["days"]

    assert len(days) == 30
    # The test may run across midnight.
    assert date.fromisoformat(days[-1]["day"]) - today in (timedelta(0), timedelta(days=1))


@pytest.mark.integration
@pytest.mark.parametrize(
    "query",
    [
        {"from": "2026-12-02", "to": "2026-12-01"},
        {"from": "2024-01-01", "to": "2026-01-01"},
        {"to": "9999-12-31"},
        {"to": "0001-01-01"},
        {"from": "yesterday"},
    ],
)
def test_bad_ranges_are_refused(admin, query):
    response = admin.get(USAGE, params=query)

    assert (response.status_code, response.json()["code"]) == (422, "validation_failed")
