from __future__ import annotations

import json
import operator
import re
import unicodedata
import uuid
from collections.abc import Sequence
from typing import Annotated, Any, NamedTuple, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Overwrite, interrupt

from rag_shared.interfaces import Cache
from rag_shared.observability import timed

from ..cache import make_key
from ..config import Settings
from ..interfaces import ChatClient, PauseStore, Retriever, SessionStore
from ..models import Activity, AgentResult, RetrievedChunk, Turn
from ..usage import current_usage
from .citations import CITATION_GROUP_RE, _validate_citations
from .paused_questions import (
    THREAD,
    dump_checkpoint,
    new_checkpointer,
    restore_checkpointer,
)
from .prompts import (
    ASK_REFUSED_MESSAGE,
    ASK_USER_RULE,
    ASK_USER_TOOL,
    BUDGET_EXHAUSTED_PROMPT,
    DUPLICATE_SEARCH_MESSAGE,
    EMPTY_INDEX_MESSAGE,
    FALLBACK_MESSAGES,
    NO_RESPONSE_MESSAGE,
    NOT_FOUND_MESSAGE,
    SEARCH_LIMIT_MESSAGE,
    SEARCH_TOOL,
    SYSTEM_PROMPT,
)
from .small_talk import REPLIES, small_talk_reply

# Activity detail for each kind of answer-cache hit.
CACHE_HIT_DETAILS = {
    "hit": "Returned a cached answer; no LLM or search calls",
    "chat_hit": "Same question earlier in this chat; no LLM or search calls",
}


# Tool-call ID of the search the code runs before the first LLM call.
FIRST_SEARCH_CALL_ID = "call_first_search"

ASK_USER = ASK_USER_TOOL["function"]["name"]

# Where LangGraph puts the pauses in its result.
INTERRUPT = "__interrupt__"

# A question to the user is plain text. Markdown can build a link from an escape
# (https:\\//) or an entity (&#47;), so what is allowed is listed, not what is forbidden.
PLAIN_TEXT = re.compile(r"[\w\s.,;:?!()'\"“”‘’/%+–-]+")
LINK = re.compile(r"//|www\.", re.IGNORECASE)
SECRET = re.compile(
    r"\b(?:mật khẩu|password|passcode|otp|pin|cvv|cvc|số thẻ|số tài khoản)\b", re.IGNORECASE
)


# Settings that can change an answer, so they are part of the answer-cache key.
# Add a new one here too, or old answers stay in use after it changes.
ANSWER_SETTINGS = (
    "chat_model",
    "embedding_model",
    "reranker_model",
    "dense_top_k",
    "bm25_top_k",
    "rerank_candidates",
    "final_top_k",
    "max_agent_tool_calls",
    "max_history_messages",
    "ask_user",
)


def _normalize_question(question: str) -> str:

    return " ".join(
        question.casefold().split()
    )


# Small-talk replies are fixed text, so they can be told apart in the history.
_SMALL_TALK_REPLIES = frozenset(REPLIES.values())


def _has_document_turns(history: list[dict]) -> bool:

    return any(
        message.get("role") == "assistant"
        and message.get("content") not in _SMALL_TALK_REPLIES
        for message in history
    )


def _message_dict(message: Any) -> dict:

    if hasattr(message, "model_dump"):

        return message.model_dump(
            exclude_none=True
        )

    if isinstance(message, dict):

        return message

    raise TypeError(
        "Unexpected LLM message object"
    )


def _tool_query(arguments: str) -> str:

    parsed = json.loads(arguments)

    if not isinstance(parsed, dict):

        raise ValueError(
            "Tool arguments must be a JSON object"
        )

    query = parsed.get("query")

    if (
        not isinstance(query, str)
        or not query.strip()
    ):

        raise ValueError(
            "search_documents requires a non-empty string query"
        )

    query = query.strip()

    if len(query) > 500:

        raise ValueError(
            "Search query is too long (maximum 500 characters)"
        )

    return query


def _question_for_user(arguments: str) -> str:
    """The model's own words reach the user here without a citation check, so keep them small."""

    parsed = json.loads(arguments)
    question = parsed.get("question") if isinstance(parsed, dict) else None

    if not isinstance(question, str):
        raise ValueError("ask_user requires a string question")

    question = " ".join(CITATION_GROUP_RE.sub("", question).split())
    question = unicodedata.normalize("NFC", question)  # \w doesn't match a separate accent

    if not 0 < len(question) <= 300:
        raise ValueError("A question to the user has 1 to 300 characters")

    if not PLAIN_TEXT.fullmatch(question) or LINK.search(question):
        raise ValueError("A question to the user is plain text without links")

    if SECRET.search(question):
        raise ValueError("A question to the user never asks for a secret")

    return question


def _format_tool_results(
    results: list[RetrievedChunk]
) -> str:

    if not results:

        return (
            "No relevant document chunks were found "
            "for this query."
        )

    parts = []

    for item in results:

        page = (
            f" page={item.page}"
            if item.page > 0
            else ""
        )

        parts.append(
            f"<evidence id=\"{item.chunk_id}\" "
            f"source=\"{item.source}\"{page}>\n"
            f"{item.text[:5000]}\n"
            f"</evidence>"
        )

    return "\n\n".join(parts)


class InvalidQuestion(ValueError):
    """The message is for the user."""


def _check_question(question: str) -> str:

    question = question.strip()

    if not question:
        raise InvalidQuestion("Question cannot be empty")

    if len(question) > 4000:
        raise InvalidQuestion("Question is too long (maximum 4000 characters)")

    return question


class _Question(TypedDict):
    """What run() puts into the graph."""

    question: str
    session_id: str


class _State(_Question):
    """One question on its way through the graph.

    A node returns only the keys it changes. Nodes never change a value in
    place: only what they return is part of the state.
    """

    # Read once, by check_cache.
    history: list[dict]
    index_version: str
    cache_keys: list[tuple[str, str]]
    cache_status: str

    # With a reducer: what a node returns is ADDED to what is there.
    messages: Annotated[list[dict], operator.add]
    activities: Annotated[list[Activity], operator.add]
    # chunk ID -> chunk, from every search in this question: the answer may
    # cite any of them.
    evidence: Annotated[dict[str, RetrievedChunk], operator.or_]

    # Without one: a new value REPLACES the old one.
    # Normalized queries already searched, so a repeat is skipped.
    searched_queries: set[str]
    # Counts toward MAX_AGENT_TOOL_CALLS, the first automatic search included.
    tool_calls_used: int

    # Set after a pause: what the agent asked the user, and the reply.
    asked: str
    reply: str

    # The result.
    answer: str
    sources: list[RetrievedChunk]


class _ToolResult(NamedTuple):
    """What one tool call gives back."""

    text: str  # for the LLM
    activity: Activity | None = None
    chunks: Sequence[RetrievedChunk] = ()


def _by_id(chunks: Sequence[RetrievedChunk]) -> dict[str, RetrievedChunk]:

    return {chunk.chunk_id: chunk for chunk in chunks}


def _is_answered(state: _State) -> bool:

    return "answer" in state


def _is_fallback(state: _State) -> bool:

    return state["answer"] in FALLBACK_MESSAGES


class AgenticRAG:

    def __init__(
        self,
        settings: Settings,
        retriever: Retriever,
        llm: ChatClient,
        memory: SessionStore,
        answer_cache: Cache | None = None,
        paused: PauseStore | None = None,
    ) -> None:

        self.settings = settings
        self.retriever = retriever
        self.llm = llm

        self.memory = memory

        # None = answer caching is off.
        self.answer_cache = answer_cache

        # None = the agent never asks the user back.
        self.paused = paused

        # Built once and shared by all requests: it holds no request data.
        self._graph = self._build_graph()

    @property
    def system_prompt(self) -> str:

        return SYSTEM_PROMPT if self.paused is None else SYSTEM_PROMPT + ASK_USER_RULE

    @property
    def tools(self) -> list[dict]:

        return [SEARCH_TOOL] if self.paused is None else [SEARCH_TOOL, ASK_USER_TOOL]

    def warm_up(self) -> None:
        """
        One throwaway LLM call with the real system prompt and tool.

        Ollama loads the model and caches this prompt prefix, so the first
        user question skips both. Uses no session memory and no answer cache.
        """

        self.llm.complete(
            [
                {
                    "role": "system",
                    "content": self.system_prompt
                },
                {
                    "role": "user",
                    "content": "hi"
                },
            ],
            tools=self.tools
        )

    def run(
        self,
        question: str,
        session_id: str | None = None
    ) -> AgentResult:
        """
        Answer one question, or go on with the one that waits for this reply.

        The steps and their order are in _build_graph.
        """

        question = _check_question(question)
        session_id = session_id or str(uuid.uuid4())

        final = self._run_graph({"question": question, "session_id": session_id})
        pauses = final.get(INTERRUPT)

        if pauses:
            asked = Activity(action="asked_user", detail="Paused until the user replies")

            return AgentResult(
                answer=pauses[0].value,
                session_id=session_id,
                activities=[*final["activities"], asked],
                cache_status=final["cache_status"],
                awaiting_reply=True,
            )

        return AgentResult(
            answer=final["answer"],
            session_id=session_id,
            activities=final["activities"],
            sources=final.get("sources", []),
            cache_status=final.get("cache_status", "not_checked"),
        )

    def _run_graph(self, message: _Question) -> dict[str, Any]:

        if self.paused is None:
            return self._graph.invoke(message)

        session_id = message["session_id"]
        waiting = self.paused.load(session_id)
        restored = None if waiting is None else restore_checkpointer(waiting)
        checkpointer = restored if restored is not None else new_checkpointer()

        final = self._graph.copy({"checkpointer": checkpointer}).invoke(
            message if restored is None else Command(resume=message["question"]),
            THREAD,
            durability="exit",
        )

        if INTERRUPT in final:
            deleted = final["history"] and not self.memory.get(session_id)
            if not deleted:
                self.paused.save(session_id, dump_checkpoint(checkpointer))
        elif waiting is not None:
            # Not before: when the LLM call failed, the user can send the reply again.
            self.paused.delete(session_id, waiting)

        return final

    def waiting_question(self, session_id: str) -> Turn | None:
        """The question that waits for the user's reply, and what the agent asked back."""

        saved = None if self.paused is None else self.paused.load(session_id)
        checkpointer = None if saved is None else restore_checkpointer(saved)

        if checkpointer is None:
            return None

        state = self._graph.copy({"checkpointer": checkpointer}).get_state(THREAD)

        return Turn(question=state.values["question"], answer=state.interrupts[0].value)

    def delete_chat(self, session_id: str) -> bool:
        """False when there is no such chat."""

        # The pause first: if Redis then fails, the chat is still in the list to try again.
        had_pause = self.paused is not None and self.paused.discard(session_id)

        return self.memory.delete(session_id) or had_pause

    # ---------- The graph ----------

    def _build_graph(self):

        graph = StateGraph(_State, input_schema=_Question)

        graph.add_node("shortcuts", self._shortcuts)
        graph.add_node("check_cache", self._check_cache)
        graph.add_node("first_search", self._first_search)
        graph.add_node("ask_llm", self._ask_llm)
        graph.add_node("run_tools", self._run_tools)
        graph.add_node("ask_user", self._ask_user)
        graph.add_node("force_answer", self._force_answer)
        graph.add_node("check_citations", self._check_citations)
        graph.add_node("remember", self._remember)

        # Each of the first three can answer by itself, which ends the question.
        graph.add_edge(START, "shortcuts")
        graph.add_conditional_edges("shortcuts", _is_answered, {True: END, False: "check_cache"})
        graph.add_conditional_edges("check_cache", _is_answered, {True: END, False: "first_search"})
        graph.add_conditional_edges("first_search", _is_answered, {True: END, False: "ask_llm"})

        # The LLM answers, searches again within the budget, or asks the user.
        graph.add_conditional_edges(
            "ask_llm", self._after_llm, ["run_tools", "ask_user", "check_citations"]
        )
        graph.add_edge("ask_user", "first_search")
        graph.add_conditional_edges("run_tools", self._after_tools, ["ask_llm", "force_answer"])
        graph.add_edge("force_answer", "check_citations")

        # Fallback replies are neither cached (the next try may work) nor
        # remembered (see FALLBACK_MESSAGES).
        graph.add_conditional_edges("check_citations", _is_fallback, {True: END, False: "remember"})
        graph.add_edge("remember", END)

        return graph.compile()

    def _after_llm(self, state: _State) -> str:

        if not state["messages"][-1].get("tool_calls"):
            return "check_citations"

        return "ask_user" if self._wants_to_ask(state) else "run_tools"

    def _after_tools(self, state: _State) -> str:

        used_up = state["tool_calls_used"] >= self.settings.max_agent_tool_calls

        return "force_answer" if used_up else "ask_llm"

    # ---------- Before the LLM ----------

    def _shortcuts(self, state: _State) -> dict:
        """Answers that need no LLM and no search."""

        question = state["question"]

        # "hi", "tên bạn là gì": a fixed reply. Only an exact whole-message
        # match counts (see small_talk.py).
        reply = small_talk_reply(question)

        if reply is not None:
            self.memory.append_turn(state["session_id"], question, reply)

            return {
                "answer": reply,
                "activities": [
                    Activity(
                        action="small_talk",
                        detail="Answered directly; no LLM or search calls",
                    )
                ],
            }

        # Nothing ingested yet: say so, instead of a misleading "not found".
        if self.retriever.chunk_count == 0:
            return {
                "answer": EMPTY_INDEX_MESSAGE,
                "activities": [
                    Activity(
                        action="empty_index",
                        detail="No documents are indexed; no LLM or search calls",
                    )
                ],
            }

        return {}

    def _check_cache(self, state: _State) -> dict:

        question, session_id = state["question"], state["session_id"]

        history = self.memory.get(session_id)
        index_version = self.retriever.index_version
        cache_keys = self._cache_keys(question, session_id, history, index_version)

        if self.answer_cache is not None:
            for hit_status, key in cache_keys:

                cached = self.answer_cache.get(key)

                if cached is None:
                    continue

                answer, cited_sources = cached

                self.memory.append_turn(session_id, question, answer, cited_sources)

                return {
                    "answer": answer,
                    "sources": list(cited_sources),
                    "cache_status": hit_status,
                    "activities": [
                        Activity(
                            action="answer_cache_hit",
                            detail=CACHE_HIT_DETAILS[hit_status],
                        )
                    ],
                }

        return {
            "history": history,
            "index_version": index_version,
            "cache_keys": cache_keys,
            "cache_status": self._cache_status(cache_keys),
        }

    def _first_search(self, state: _State) -> dict:
        """Search with the question itself, in code. After a pause: with the reply too.

        The model only decides whether to search AGAIN. Left to decide alone,
        a small model skips the search when an earlier "not found" is in the
        chat history, then answers from memory.
        """

        conversation = [*state["history"], {"role": "user", "content": state["question"]}]
        query = state["question"]
        detail = "Automatic first search with the question"

        if "reply" in state:
            conversation += [
                {"role": "assistant", "content": state["asked"]},
                {"role": "user", "content": state["reply"]},
            ]
            query = f"{query} {state['reply']}"
            detail = "Automatic search with the question and the reply"

        chunks, activity = self._search(query, detail=detail)

        if not chunks:
            # Nothing to answer from, so don't let the LLM guess.
            return {"answer": NOT_FOUND_MESSAGE, "activities": [activity]}

        with timed("context"):
            messages = self._first_messages(query, conversation, chunks)

        # Overwrite: after a pause, the new passages take the place of the old
        # ones. A small context window has no room for both.
        return {
            "messages": Overwrite(messages),
            "activities": [activity],
            "evidence": Overwrite(_by_id(chunks)),
            "searched_queries": {_normalize_question(query)},
            "tool_calls_used": 1,
        }

    # ---------- The LLM loop ----------

    def _ask_llm(self, state: _State) -> dict:

        # One question to the user is enough.
        tools = [SEARCH_TOOL] if "reply" in state else self.tools

        return {"messages": [self._call_llm(state["messages"], tools=tools)]}

    def _call_llm(self, messages: list[dict], tools: list[dict] | None = None) -> dict:
        """The LLM's reply. Counts the call for the user's usage."""

        usage = current_usage()
        usage.start_call()  # before it: a call that times out counts too
        response = self.llm.complete(messages, tools=tools)
        usage.add_tokens(getattr(response, "usage", None))

        return _message_dict(response.choices[0].message)

    def _run_tools(self, state: _State) -> dict:
        """Run the tool calls of the last LLM message, one after the other."""

        messages: list[dict] = []
        activities: list[Activity] = []
        evidence: dict[str, RetrievedChunk] = {}
        searched = set(state["searched_queries"])
        used = state["tool_calls_used"]

        for call in state["messages"][-1]["tool_calls"]:

            # Enforce the retrieval budget.
            if used >= self.settings.max_agent_tool_calls:
                result = _ToolResult(
                    SEARCH_LIMIT_MESSAGE,
                    Activity(
                        action="limit_reached",
                        detail="Maximum tool-call budget reached"
                    ),
                )
            else:
                used += 1
                result = self._run_tool_call(call["function"], searched)

            # Send the tool's result (evidence or an error) back to the LLM.
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": result.text,
                }
            )
            evidence |= _by_id(result.chunks)

            if result.activity is not None:
                activities.append(result.activity)

        return {
            "messages": messages,
            "activities": activities,
            "evidence": evidence,
            "searched_queries": searched,
            "tool_calls_used": used,
        }

    def _wants_to_ask(self, state: _State) -> str | None:
        """The question for the user in the last LLM message. None when it may not be asked."""

        if self.paused is None or "reply" in state:
            return None

        for call in state["messages"][-1]["tool_calls"]:
            if call["function"]["name"] == ASK_USER:
                try:
                    return _question_for_user(call["function"]["arguments"])
                except ValueError:
                    continue

        return None

    def _ask_user(self, state: _State) -> dict:
        """Pause until the user replies.

        On the reply, LangGraph runs this node again from its first line, and
        interrupt() returns the reply. So nothing before it may have an effect.
        """

        asked = self._wants_to_ask(state)
        reply = interrupt(asked)

        return {
            "asked": asked,
            "reply": reply,
            # The answer now depends on the reply, which is not in these keys.
            "cache_keys": [],
            "cache_status": "not_checked",
            # The steps before the pause were in the response that asked.
            "activities": Overwrite(
                [Activity(action="user_replied", detail="Continued with the user's reply")]
            ),
        }

    def _force_answer(self, state: _State) -> dict:
        """Budget used up: one last call WITHOUT tools forces an answer."""

        stop = {"role": "system", "content": BUDGET_EXHAUSTED_PROMPT}
        return {"messages": [stop, self._call_llm([*state["messages"], stop])]}

    def _run_tool_call(self, function: dict, searched: set[str]) -> _ToolResult:
        """Run one tool call from the LLM. Adds its query to `searched`."""

        if function["name"] == ASK_USER and self.paused is not None:
            return _ToolResult(
                ASK_REFUSED_MESSAGE,
                Activity(
                    action="invalid_tool_request",
                    detail="A question to the user was not allowed"
                ),
            )

        if function["name"] != "search_documents":
            return _ToolResult(f"Unsupported tool: {function['name']}")

        # Note: this also turns a ValueError or TypeError raised by the search
        # itself (not only by bad arguments) into "Invalid search request".
        try:
            return self._search_for_llm(function["arguments"], searched)

        except (ValueError, TypeError, json.JSONDecodeError) as exc:

            return _ToolResult(
                f"Invalid search request: {exc}",
                Activity(
                    action="invalid_tool_request",
                    detail=str(exc)
                ),
            )

    def _search_for_llm(self, arguments: str, searched: set[str]) -> _ToolResult:
        """A search the LLM asked for, unless it repeats an earlier one."""

        query = _tool_query(arguments)
        normalized_query = _normalize_question(query)

        if normalized_query in searched:

            return _ToolResult(
                DUPLICATE_SEARCH_MESSAGE,
                Activity(
                    action="duplicate_search_skipped",
                    query=query
                ),
            )

        searched.add(normalized_query)

        chunks, activity = self._search(query)

        with timed("context"):
            return _ToolResult(_format_tool_results(chunks), activity, chunks)

    def _search(
        self,
        query: str,
        detail: str = "Hybrid retrieval + cross-encoder reranking",
    ) -> tuple[list[RetrievedChunk], Activity]:
        """Run one hybrid search. Returns the chunks and a record of the search."""

        chunks = self.retriever.search(query)

        return chunks, Activity(
            action="search_documents",
            query=query,
            result_count=len(chunks),
            detail=detail,
        )

    def _first_messages(
        self,
        query: str,
        conversation: list[dict],
        first_results: list[RetrievedChunk],
    ) -> list[dict]:
        """The prompt the LLM reads first.

        The first search result is shown as if the LLM had called the tool
        itself: the format it was trained on.
        """

        return [
            {
                "role": "system",
                "content": self.system_prompt
            },
            *conversation,
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": FIRST_SEARCH_CALL_ID,
                        "type": "function",
                        "function": {
                            "name": "search_documents",
                            "arguments": json.dumps(
                                {"query": query},
                                ensure_ascii=False
                            ),
                        },
                    }
                ],
            },
            {
                "role": "tool",
                "tool_call_id": FIRST_SEARCH_CALL_ID,
                "content": _format_tool_results(first_results),
            },
        ]

    # ---------- After the LLM ----------

    def _check_citations(self, state: _State) -> dict:
        """Keep the answer only if it cites chunks that were retrieved."""

        text = (state["messages"][-1].get("content") or "").strip()

        if not text:
            return {"answer": NO_RESPONSE_MESSAGE, "sources": []}

        answer, cited_sources = _validate_citations(text, state["evidence"])

        return {"answer": answer, "sources": cited_sources}

    def _remember(self, state: _State) -> dict:

        answer, cited_sources = state["answer"], state["sources"]

        # If an ingest finished while the LLM was working, the answer may use
        # the new documents, but its keys say the old index: don't cache it.
        same_index = self.retriever.index_version == state["index_version"]

        if self.answer_cache is not None and same_index:
            for _, key in state["cache_keys"]:
                self.answer_cache.set(key, (answer, tuple(cited_sources)))

        # Store this turn in the current session. A pause makes it two turns.
        session_id, question = state["session_id"], state["question"]
        # The user may have deleted the chat while the LLM was working.
        had_turns = bool(state["history"])

        if "reply" in state:
            self.memory.append_turn(
                session_id, question, state["asked"], only_existing=had_turns
            )
            question = state["reply"]

        self.memory.append_turn(
            session_id, question, answer, cited_sources, only_existing=had_turns
        )

        return {}

    # ---------- Answer cache ----------

    def _answer_cache_key(
        self,
        question: str,
        index_version: str,
        session_id: str = ""
    ) -> str:
        """Everything that can change the answer is in the key, so a change
        makes a new key and the old answer is never read again.

        The index version stays readable, to find one index's entries in Redis.
        """

        parts = [
            _normalize_question(question),
            self.system_prompt,
            *(json.dumps(tool, sort_keys=True) for tool in self.tools),
            *(f"{name}={getattr(self.settings, name)}" for name in ANSWER_SETTINGS),
        ]

        if session_id:
            parts.insert(0, f"chat:{session_id}")

        return f"{index_version}:{make_key(*parts)}"

    def _cache_keys(
        self,
        question: str,
        session_id: str,
        history: list[dict],
        index_version: str,
    ) -> list[tuple[str, str]]:
        """(cache status on a hit, key) for each answer cache to check.

        Two kinds of key in the same store:
        - shared: any chat can reuse it, but only while no earlier turn can
          change what the question means. Small talk ("hi") can't.
        - this chat: the same question asked again in the same chat.
        """

        if self.answer_cache is None:
            return []

        keys: list[tuple[str, str]] = []

        if not _has_document_turns(history):
            keys.append(("hit", self._answer_cache_key(question, index_version)))

        keys.append(("chat_hit", self._answer_cache_key(question, index_version, session_id)))

        return keys

    def _cache_status(self, cache_keys: list[tuple[str, str]]) -> str:
        """For the "Chat completed" log, so the hit rate can be measured."""

        if self.answer_cache is None:
            return "off"

        if len(cache_keys) == 2:
            return "miss"

        return "chat_miss"  # only this chat's cache was checked
