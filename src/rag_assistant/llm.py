from __future__ import annotations

from .config import Settings
from .observability import timed


class OllamaChatClient:
    """OpenAI-compatible client pointed at the local Ollama server."""

    def __init__(self, settings: Settings) -> None:

        from openai import OpenAI

        self.model = settings.ollama_model

        self.client = OpenAI(
            base_url=settings.ollama_base_url,
            api_key=settings.ollama_api_key,
            timeout=settings.llm_timeout_seconds,
            max_retries=1,
        )

    def complete(
            self,
            messages: list[dict],
            tools: list[dict] | None = None
    ):
        kwargs = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.1
        }

        if tools:
            # Ollama's OpenAI-compatible endpoint supports tools,
            # but this implementation does not send tool_choice.
            kwargs["tools"] = tools

        # One chat can call the LLM several times; the times add up under "llm".
        with timed("llm"):
            return self.client.chat.completions.create(**kwargs)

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