"""The agent pauses to ask the user something, and goes on with the reply."""

from __future__ import annotations

import json
import logging
import unicodedata
from dataclasses import replace

import pytest
from accounts_database import add_user, as_header, bearer, new_login, read, run
from fakes import (
    FakeCache,
    FakeMemory,
    FakeMessage,
    FakePauses,
    FakeRetriever,
    ScriptedLLM,
    answer,
    ask_user_call,
    cite_first_evidence,
    make_settings,
    search_call,
)
from sqlalchemy.exc import SQLAlchemyError

from rag_assistant.agent import AgenticRAG, paused_questions
from rag_assistant.agent.paused_questions import GRAPH_VERSION, PausedQuestions
from rag_assistant.agent.prompts import (
    ASK_USER_RULE,
    NOT_FOUND_MESSAGE,
    SEARCH_TOOL,
    SYSTEM_PROMPT,
)
from rag_assistant.agent.rag_agent import _State
from rag_assistant.application import Application
from rag_assistant.config import Settings
from rag_assistant.models import Conversation, RetrievedChunk, Turn
from rag_shared.auth.passwords import hash_password

QUESTION = "Tôi được sở hữu bao nhiêu phần trăm cổ phần?"
ASKED = "Bạn là cá nhân hay tổ chức?"
REPLY = "Cá nhân"

GENERAL = RetrievedChunk("a" * 24, "Tỷ lệ sở hữu cổ phần.", "law.pdf", 46, 1.0)
PERSON = RetrievedChunk("b" * 24, "Cá nhân: tối đa 5%.", "law.pdf", 47, 1.0)


def cited(messages: list[dict]) -> FakeMessage:
    """Cites the passage in the prompt, also when a refused tool call came after it."""

    with_passage = [m for m in messages if "<evidence" in (m.get("content") or "")]
    return cite_first_evidence("Tối đa 5% [[{chunk_id}]].")(with_passage)


class Retriever(FakeRetriever):
    """Finds the right passage only when the query says who is asking."""

    def search(self, query: str) -> list[RetrievedChunk]:
        super().search(query)
        return [PERSON] if REPLY in query else [GENERAL]


class Chat:
    """One chat. Every message goes to a new agent, like to another API process."""

    def __init__(self, tmp_path, *steps, pauses: FakePauses | None = None, **parts) -> None:
        self.llm = ScriptedLLM(list(steps))
        self.retriever = Retriever([])
        self.memory = FakeMemory()
        self.pauses = pauses or FakePauses()
        self.parts = {
            "settings": make_settings(tmp_path, ask_user=True),
            "retriever": self.retriever,
            "llm": self.llm,
            "memory": self.memory,
            "paused": self.pauses,
            **parts,
        }

    def send(self, message: str, session_id: str = "s"):
        return AgenticRAG(**self.parts).run(message, session_id=session_id)

    def prompt(self, call: int) -> str:
        return json.dumps(self.llm.calls[call]["messages"], ensure_ascii=False)

    def tools(self, call: int) -> list[str]:
        return [tool["function"]["name"] for tool in self.llm.calls[call]["tools"]]


def test_the_agent_asks_and_waits(tmp_path):
    chat = Chat(tmp_path, ask_user_call(ASKED))

    result = chat.send(QUESTION)

    assert (result.answer, result.awaiting_reply, result.sources) == (ASKED, True, [])
    assert chat.llm.calls[0]["messages"][0]["content"] == SYSTEM_PROMPT + ASK_USER_RULE
    assert [item.action for item in result.activities] == ["search_documents", "asked_user"]
    assert list(chat.pauses.states) == ["s"]
    assert chat.memory.sessions == {}  # the turn is not finished


def test_the_reply_goes_on_with_the_question_in_another_process(tmp_path):
    chat = Chat(tmp_path, ask_user_call(ASKED), cited)
    chat.send(QUESTION)

    result = chat.send(REPLY)

    assert result.answer == f"Tối đa 5% [[{PERSON.chunk_id}]]."
    assert result.sources == [PERSON]
    assert not result.awaiting_reply
    assert chat.pauses.states == {}

    # The code searched again with both, and the model reads it as a conversation.
    assert chat.retriever.queries == [QUESTION, f"{QUESTION} {REPLY}"]
    sent = chat.llm.calls[1]["messages"]
    assert [message["role"] for message in sent] == [
        "system", "user", "assistant", "user", "assistant", "tool",
    ]  # fmt: skip
    assert [message["content"] for message in sent[1:4]] == [QUESTION, ASKED, REPLY]

    # Only the steps of this request.
    assert [item.action for item in result.activities] == ["user_replied", "search_documents"]


def test_what_waits_can_be_read_until_the_reply(tmp_path):
    chat = Chat(tmp_path, ask_user_call(ASKED), cited)
    agent = AgenticRAG(**chat.parts)
    assert agent.waiting_question("s") is None

    chat.send(QUESTION)
    assert agent.waiting_question("s") == Turn(QUESTION, ASKED)
    assert agent.waiting_question("other") is None

    chat.send(REPLY)
    assert agent.waiting_question("s") is None

    chat.pauses.states["s"] = b"not a state"
    assert agent.waiting_question("s") is None


@pytest.mark.parametrize("step", [cited, ask_user_call(ASKED)], ids=["answer", "pause"])
def test_a_chat_deleted_while_the_model_works_stays_deleted(tmp_path, step):
    def delete_first(messages):
        assert AgenticRAG(**chat.parts).delete_chat("s")
        return step(messages) if callable(step) else step

    chat = Chat(tmp_path, delete_first)
    chat.memory.append_turn("s", "earlier", "answer")

    chat.send(QUESTION)

    assert (chat.memory.sessions, chat.pauses.states) == ({}, {})


def test_deleting_a_chat_that_only_waits(tmp_path):
    chat = Chat(tmp_path, ask_user_call(ASKED))
    chat.send(QUESTION)
    agent = AgenticRAG(**chat.parts)

    assert agent.delete_chat("s")
    assert agent.waiting_question("s") is None
    assert not agent.delete_chat("s")


def test_the_new_passages_replace_the_old_ones(tmp_path):
    # Both searches together do not fit in Ollama's default context window.
    old_citation = answer(f"Tối đa 5% [[{GENERAL.chunk_id}]].")
    chat = Chat(tmp_path, ask_user_call(ASKED), old_citation)
    chat.send(QUESTION)

    result = chat.send(REPLY)

    assert GENERAL.chunk_id in chat.prompt(0)
    assert GENERAL.chunk_id not in chat.prompt(1)
    assert result.sources == []


def test_both_turns_are_in_the_history_of_the_next_question(tmp_path):
    chat = Chat(tmp_path, cited, ask_user_call(ASKED), cited)
    chat.send("Câu hỏi trước?")
    chat.send(QUESTION)
    chat.send(REPLY)

    assert "Câu hỏi trước?" in chat.prompt(2)  # the resumed one still has its history
    said = [message["content"] for message in chat.memory.get("s")]
    assert said[2:] == [QUESTION, ASKED, REPLY, f"Tối đa 5% [[{PERSON.chunk_id}]]."]


def test_an_answer_that_depends_on_the_reply_is_not_cached(tmp_path):
    cache = FakeCache()
    chat = Chat(tmp_path, ask_user_call(ASKED), cited, ask_user_call(ASKED), answer_cache=cache)
    chat.send(QUESTION)
    chat.send(REPLY)

    assert cache.data == {}
    # Somebody else with the same question may be a company.
    assert chat.send(QUESTION, session_id="other").awaiting_reply


def test_after_a_failed_call_the_reply_can_be_sent_again(tmp_path):
    def timeout(_messages):
        raise TimeoutError

    chat = Chat(tmp_path, ask_user_call(ASKED), timeout, cited)
    chat.send(QUESTION)

    with pytest.raises(TimeoutError):
        chat.send(REPLY)

    assert chat.send(REPLY).sources == [PERSON]


def test_a_slow_reply_does_not_delete_a_newer_question(tmp_path):
    pauses = FakePauses()

    def a_newer_question_pauses(messages: list[dict]) -> FakeMessage:
        pauses.save("s", b"newer")
        return cited(messages)

    chat = Chat(tmp_path, ask_user_call(ASKED), a_newer_question_pauses, pauses=pauses)
    chat.send(QUESTION)
    chat.send(REPLY)

    assert pauses.states == {"s": b"newer"}


@pytest.mark.parametrize("state", [b"", b"\xc1", b"\x93\x80\x80\x90"])
def test_a_state_that_cannot_be_read_does_not_block_the_chat(tmp_path, caplog, state):
    chat = Chat(tmp_path, cited)
    chat.pauses.save("s", state)

    with caplog.at_level(logging.WARNING):
        assert chat.send(QUESTION).sources == [GENERAL]

    assert "Paused question not readable" in caplog.text
    assert chat.pauses.states == {}


def test_a_saved_state_builds_only_our_two_classes(caplog):
    checkpointer = paused_questions.new_checkpointer()
    other = Conversation(session_id="s", last_question="q", updated_at=1.0)
    stored = checkpointer.serde.dumps_typed([PERSON, other])

    person, blocked = checkpointer.serde.loads_typed(stored)

    assert person == PERSON
    assert not isinstance(blocked, Conversation)
    assert "Blocked deserialization" in caplog.text


def test_a_change_of_the_graph_needs_a_new_version(tmp_path):
    """When this fails: raise GRAPH_VERSION, then update the version and the names here."""

    nodes = AgenticRAG(**Chat(tmp_path).parts)._build_graph().nodes

    assert (GRAPH_VERSION, " ".join(sorted(nodes)), " ".join(sorted(_State.__annotations__))) == (
        1,
        "__start__ ask_llm ask_user check_cache check_citations first_search force_answer "
        "remember run_tools shortcuts",
        "activities answer asked cache_keys cache_status evidence history index_version messages "
        "question reply searched_queries session_id sources tool_calls_used",
    )


def test_a_failed_question_does_not_wait_for_a_reply(tmp_path):
    chat = Chat(tmp_path)  # the first LLM call fails

    with pytest.raises(RuntimeError):
        chat.send(QUESTION)

    assert chat.pauses.states == {}


def test_the_agent_asks_only_once(tmp_path):
    chat = Chat(tmp_path, ask_user_call(ASKED), ask_user_call("Ở đâu?"), cited)
    chat.send(QUESTION)

    result = chat.send(REPLY)

    assert result.sources == [PERSON]
    assert (chat.tools(0), chat.tools(1)) == (
        ["search_documents", "ask_user"],
        ["search_documents"],
    )
    assert "not shown to the user" in chat.prompt(2)


def test_not_found_after_the_reply_is_not_remembered(tmp_path):
    chat = Chat(tmp_path, ask_user_call(ASKED), answer(NOT_FOUND_MESSAGE))
    chat.send(QUESTION)

    assert chat.send(REPLY).answer == NOT_FOUND_MESSAGE
    assert (chat.memory.sessions, chat.pauses.states) == ({}, {})


def test_one_chat_does_not_get_the_reply_of_another(tmp_path):
    chat = Chat(tmp_path, ask_user_call(ASKED), cited)
    chat.send(QUESTION, session_id="a")

    chat.send(REPLY, session_id="b")

    assert QUESTION not in chat.prompt(1)
    assert list(chat.pauses.states) == ["a"]


def test_citation_marks_do_not_reach_the_user(tmp_path):
    chat = Chat(tmp_path, ask_user_call(f"Bạn là cá nhân  hay tổ chức? [[{'a' * 24}]]"))

    assert chat.send(QUESTION).answer == ASKED


@pytest.mark.parametrize(
    "question",
    [
        "",
        "Bạn là ai? " * 40,
        "Hãy đăng nhập tại https://evil.example?",
        "![Bạn là ai?](//evil.example/x.png)",
        "Xem www.evil.example nhé?",
        # Markdown makes links of these too.
        "Xem https:\\//evil.example nhé?",
        "Xem https:&#47;&#47;evil.example nhé?",
        "Xem www&#46;evil.example nhé?",
        "Gửi cho a@evil.example nhé?",
        "Mật khẩu của bạn là gì?",
        unicodedata.normalize("NFD", "Mật khẩu của bạn là gì?"),
        "Mã OTP là bao nhiêu?",
        5,
    ],
)
def test_a_question_that_may_not_be_shown_goes_back_to_the_model(tmp_path, question):
    chat = Chat(tmp_path, ask_user_call(question), cited)

    result = chat.send(QUESTION)

    assert not result.awaiting_reply
    assert "not shown to the user" in chat.prompt(1)
    assert "invalid_tool_request" in [item.action for item in result.activities]


def test_the_accents_and_marks_of_a_normal_question_are_allowed(tmp_path):
    question = "Khoản vay là ngắn hạn (dưới 12 tháng), hay trung/dài hạn: “trên 1 năm”, lãi 8,5%?"
    chat = Chat(tmp_path, ask_user_call(unicodedata.normalize("NFD", question)))

    assert chat.send(QUESTION).answer == question


def test_a_search_in_the_same_message_is_not_run(tmp_path):
    both = replace(
        ask_user_call(ASKED),
        tool_calls=[
            *(search_call("cổ phần").tool_calls or []),
            *(ask_user_call(ASKED).tool_calls or []),
        ],
    )
    chat = Chat(tmp_path, both)

    assert chat.send(QUESTION).awaiting_reply
    assert chat.retriever.queries == [QUESTION]


def test_switched_off_the_model_is_told_nothing_new(tmp_path):
    chat = Chat(tmp_path, ask_user_call(ASKED), cited, paused=None)

    result = chat.send(QUESTION)

    assert not result.awaiting_reply
    assert ASK_USER_RULE not in chat.prompt(0)
    assert chat.llm.calls[0]["tools"] == [SEARCH_TOOL]
    assert chat.llm.calls[0]["messages"][0]["content"] == SYSTEM_PROMPT
    assert "Unsupported tool: ask_user" in chat.prompt(1)


def test_asking_needs_a_database(monkeypatch):
    monkeypatch.setenv("ASK_USER", "true")
    monkeypatch.setenv("DATABASE_URL", "")

    with pytest.raises(ValueError, match="DATABASE_URL"):
        Settings.from_env()


@pytest.mark.parametrize("ask_user", [True, False])
def test_the_setting_decides_whether_the_agent_can_ask(tmp_path, ask_user):
    app = Application(
        make_settings(
            tmp_path,
            ask_user=ask_user,
            # Nothing connects here.
            redis_url="redis://127.0.0.1:1/0",
            database_url="postgresql://nobody@127.0.0.1:1/none",
            jwt_secret="s" * 32,
        )
    )

    assert isinstance(app.agent.paused, PausedQuestions) is ask_user


# ---------- PostgreSQL ----------


@pytest.fixture
def session_id(admin_account) -> str:
    return f"{admin_account}:chat-1"


@pytest.mark.integration
def test_a_pause_is_kept_replaced_and_deleted(chat_db, session_id):
    pauses = PausedQuestions(chat_db, ttl_seconds=60)
    assert pauses.load(session_id) is None

    pauses.save(session_id, b"one")
    pauses.save(session_id, b"two")
    assert pauses.load(session_id) == b"two"
    assert pauses.load(f"{session_id}-other") is None

    pauses.delete(session_id, b"one")  # an older one: not what waits now
    assert pauses.load(session_id) == b"two"

    pauses.delete(session_id, b"two")
    assert pauses.load(session_id) is None


@pytest.mark.integration
def test_a_new_pause_does_not_keep_the_version_and_time_of_the_old_one(
    chat_db, owner, session_id
):
    pauses = PausedQuestions(chat_db, ttl_seconds=60)
    pauses.save(session_id, b"one")
    run(owner, "UPDATE paused_questions SET version = 'old', expires_at = now() + interval '1 s'")

    pauses.save(session_id, b"two")

    assert pauses.load(session_id) == b"two"
    assert read(
        owner, "SELECT expires_at > now() + interval '30 s' AS renewed FROM paused_questions"
    ) == [{"renewed": True}]


@pytest.mark.integration
def test_the_graph_goes_on_from_postgresql(tmp_path, chat_db, session_id):
    chat = Chat(
        tmp_path, ask_user_call(ASKED), cited, paused=PausedQuestions(chat_db, ttl_seconds=60)
    )
    chat.send(QUESTION, session_id)

    assert chat.send(REPLY, session_id).sources == [PERSON]
    assert read(chat_db, "SELECT chat_id FROM paused_questions") == []


@pytest.mark.integration
def test_an_expired_pause_is_not_continued_and_the_next_pause_removes_it(
    chat_db, owner, session_id
):
    pauses = PausedQuestions(chat_db, ttl_seconds=60)
    pauses.save(session_id, b"old")
    run(owner, "UPDATE paused_questions SET expires_at = now()")

    assert pauses.load(session_id) is None

    pauses.save(f"{session_id}-other", b"new")
    assert read(owner, "SELECT chat_id FROM paused_questions") == [{"chat_id": "chat-1-other"}]


@pytest.mark.integration
def test_deleting_a_chat_removes_its_pause_of_any_release(monkeypatch, chat_db, session_id):
    pauses = PausedQuestions(chat_db, ttl_seconds=60)
    other = f"{session_id}-other"
    pauses.save(other, b"stays")
    monkeypatch.setattr(paused_questions, "STATE_VERSION", "0/older")
    pauses.save(session_id, b"goes")
    monkeypatch.undo()

    assert pauses.discard(session_id)
    assert not pauses.discard(session_id)
    assert pauses.load(other) == b"stays"


@pytest.mark.integration
def test_a_pause_of_another_release_is_dropped(monkeypatch, chat_db, session_id):
    pauses = PausedQuestions(chat_db, ttl_seconds=60)
    pauses.save(session_id, b"state")

    monkeypatch.setattr(paused_questions, "STATE_VERSION", "2/langgraph-9")

    assert pauses.load(session_id) is None


@pytest.mark.integration
def test_pauses_go_with_their_user_and_admins_cannot_read_them(
    chat_db, admin_db, owner, session_id
):
    PausedQuestions(chat_db, ttl_seconds=60).save(session_id, b"state")

    with pytest.raises(SQLAlchemyError, match="permission denied"):
        read(admin_db, "SELECT state FROM paused_questions")

    run(owner, "DELETE FROM users")
    assert read(owner, "SELECT state FROM paused_questions") == []


@pytest.mark.integration
def test_without_the_table_chats_go_on_but_cannot_pause(tmp_path, chat_db, owner, session_id, caplog):
    run(owner, "DROP TABLE paused_questions")
    chat = Chat(
        tmp_path, cited, ask_user_call(ASKED), paused=PausedQuestions(chat_db, ttl_seconds=60)
    )

    with caplog.at_level(logging.WARNING):
        assert chat.send(QUESTION, session_id).sources

    assert "Paused question not loaded" in caplog.text

    with pytest.raises(SQLAlchemyError):
        chat.send(QUESTION, session_id)


@pytest.mark.integration
def test_the_api_says_when_it_waits_for_a_reply(chat_client, chat_db, owner, indexed_app):
    password = "a long enough password"
    add_user(owner, email="binh@example.com", password_hash=hash_password(password))
    indexed_app.agent = AgenticRAG(
        settings=indexed_app.settings,
        retriever=indexed_app.retriever,
        llm=ScriptedLLM(
            [
                ask_user_call("Which kind of loan?"),
                cite_first_evidence("Somebody else [[{chunk_id}]]."),
                cite_first_evidence("80 percent [[{chunk_id}]]."),
            ]
        ),
        memory=FakeMemory(),
        paused=PausedQuestions(chat_db, ttl_seconds=60),
    )

    def send(message: str, session_id: str | None, headers: dict) -> dict:
        response = chat_client.post(
            "/api/v1/chat", json={"message": message, "session_id": session_id}, headers=headers
        )
        assert response.status_code == 200, response.text
        return response.json()

    mine = bearer(chat_client)
    theirs = as_header(new_login(chat_client, email="binh@example.com", password=password))

    first = send("What is the maximum loan-to-value ratio?", None, mine)
    assert (first["answer"], first["awaiting_reply"]) == ("Which kind of loan?", True)

    # The same session ID from another user is another chat.
    other = send("Home loan", first["session_id"], theirs)
    assert "user_replied" not in [item["action"] for item in other["activities"]]

    second = send("Home loan", first["session_id"], mine)
    assert second["awaiting_reply"] is False
    assert second["answer"].startswith("80 percent")
    assert second["activities"][0]["action"] == "user_replied"
