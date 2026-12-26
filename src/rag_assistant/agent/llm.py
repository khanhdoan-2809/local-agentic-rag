from __future__ import annotations

import time

from ..config import Settings
from ..models import Conversation
from ..observability import DeadlineExceeded, remaining_seconds, timed

# Don't start an LLM call with less time than this left: it cannot finish.
MIN_LLM_CALL_SECONDS = 1.0


class OllamaChatClient:
    """OpenAI-compatible client pointed at the local Ollama server."""

    def __init__(self, settings: Settings) -> None:

        from openai import OpenAI

        self.model = settings.ollama_model
        self.timeout_seconds = float(settings.llm_timeout_seconds)
        self.keep_alive = settings.llm_keep_alive

        self.client = OpenAI(
            base_url=settings.ollama_base_url,
            api_key=settings.ollama_api_key,
            timeout=self.timeout_seconds,
            # No automatic retries: a retry doubles the worst case, and a local
            # model that timed out once will usually time out again.
            max_retries=0,
        )

    def _call_timeout(self) -> tuple[float, bool]:
        """
        The smaller of LLM_TIMEOUT_SECONDS and the time left in the request.

        Also returns True when the request deadline is the tighter limit,
        so a timeout can be reported as the right kind.
        """

        remaining = remaining_seconds()

        if remaining is None:
            return self.timeout_seconds, False

        if remaining < MIN_LLM_CALL_SECONDS:
            raise DeadlineExceeded(
                "Request deadline reached before the next LLM call"
            )

        if remaining < self.timeout_seconds:
            return remaining, True

        return self.timeout_seconds, False

    def complete(
            self,
            messages: list[dict],
            tools: list[dict] | None = None
    ):
        from openai import APITimeoutError

        timeout, limited_by_deadline = self._call_timeout()

        kwargs = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.1,
            "timeout": timeout,
        }

        if tools:
            # Ollama's OpenAI-compatible endpoint supports tools,
            # but this implementation does not send tool_choice.
            kwargs["tools"] = tools

        if self.keep_alive:
            # Not an OpenAI field: Ollama reads it to decide when to unload the
            # model. Sent every time, so no request falls back to the 5 min default.
            kwargs["extra_body"] = {"keep_alive": self.keep_alive}

        # One chat can call the LLM several times; the times add up under "llm".
        with timed("llm"):
            try:
                return self.client.chat.completions.create(**kwargs)

            except APITimeoutError as exc:
                if limited_by_deadline:
                    raise DeadlineExceeded(
                        "Request deadline reached during an LLM call"
                    ) from exc

                raise TimeoutError(
                    f"LLM call took longer than {timeout:.0f} s"
                ) from exc

class SessionMemory:
    """Small in-memory conversation history, isolated by session ID."""

    def __init__(
            self,
            max_messages: int = 10) -> None:

        from threading import Lock
        self.max_messages = max_messages
        self._sessions: dict[
            str,
            list[dict[str, str]]
        ] = {}

        self._updated_at: dict[str, float] = {}
        self._lock = Lock()

    def get(self, session_id: str) -> list[dict[str, str]]:
        with self._lock:
            return [
                dict(item)
                for item in self._sessions.get(
                    session_id,
                    []
                )
            ]

    def append_turn(self, session_id: str, user: str, assistant: str):
        with self._lock:
            history = self._sessions.setdefault(
                session_id,
                []
            )

            history.extend(
                [
                    {
                        "role": "user",
                        "content": user
                    },
                    {
                        "role": "assistant",
                        "content": assistant
                    },
                ]
            )

            self._sessions[session_id] = (
                history[-self.max_messages:]
            )

            self._updated_at[session_id] = time.time()

    def list_sessions(self, client: str, limit: int = 50) -> list[Conversation]:
        prefix = f"{client}:"

        with self._lock:
            conversations = [
                Conversation(
                    session_id=key.removeprefix(prefix),
                    last_question=history[-2]["content"],
                    updated_at=self._updated_at[key],
                )
                for key, history in self._sessions.items()
                if key.startswith(prefix) and len(history) >= 2
            ]

        conversations.sort(key=lambda item: item.updated_at, reverse=True)
        return conversations[:limit]