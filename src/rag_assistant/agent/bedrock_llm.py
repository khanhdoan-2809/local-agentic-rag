"""Bedrock chat client with the same complete() as OllamaChatClient.

The agent speaks OpenAI format. This client translates each request to the
Bedrock Converse API and the reply back, so the agent loop does not change.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from openai.types.chat import ChatCompletionMessage

from ..config import Settings
from ..observability import timed


def to_converse(messages: list[dict], tools: list[dict] | None) -> dict:
    """OpenAI messages -> converse() arguments."""

    system = []
    turns = []  # Converse: user and assistant turns must alternate
    used_tools = []

    def add(role: str, blocks: list[dict]) -> None:
        if not blocks:
            return
        if turns and turns[-1]["role"] == role:
            turns[-1]["content"] += blocks  # same side twice in a row: merge
        else:
            turns.append({"role": role, "content": blocks})

    for message in messages:
        role = message["role"]
        text = message.get("content") or ""

        if role == "system" and not turns:
            system.append({"text": text})

        elif role in ("system", "user"):
            # A system note in the middle of the chat becomes user text:
            # Converse has only one system field, at the start.
            add("user", [{"text": text}] if text else [])

        elif role == "assistant":
            # No empty text block: Converse rejects it.
            blocks = [{"text": text}] if text else []
            for call in message.get("tool_calls") or []:
                used_tools.append(call["function"]["name"])
                blocks.append({"toolUse": {
                    "toolUseId": call["id"],
                    "name": call["function"]["name"],
                    "input": json.loads(call["function"]["arguments"]),
                }})
            add("assistant", blocks)

        elif role == "tool":
            # A tool result goes inside a user turn.
            add("user", [{"toolResult": {
                "toolUseId": message["tool_call_id"],
                "content": [{"text": text}],
            }}])

    request = {
        "system": system,
        "messages": turns,
        "inferenceConfig": {"temperature": 0.1},
    }

    # Converse needs toolConfig whenever the history has tool calls, even on
    # the agent's last call, which sends no tools.
    specs = [
        {"toolSpec": {
            "name": tool["function"]["name"],
            "description": tool["function"]["description"],
            "inputSchema": {"json": tool["function"]["parameters"]},
        }}
        for tool in tools or []
    ] or [
        {"toolSpec": {"name": name, "inputSchema": {"json": {"type": "object"}}}}
        for name in set(used_tools)
    ]
    if specs:
        request["toolConfig"] = {"tools": specs}

    return request


def from_converse(response: dict) -> SimpleNamespace:
    """converse() reply -> the OpenAI shape the agent reads: .choices[0].message."""

    blocks = response["output"]["message"]["content"]

    tool_calls = [
        {
            "id": block["toolUse"]["toolUseId"],
            "type": "function",
            "function": {
                "name": block["toolUse"]["name"],
                "arguments": json.dumps(block["toolUse"]["input"], ensure_ascii=False),
            },
        }
        for block in blocks
        if "toolUse" in block
    ]

    # The OpenAI SDK's own message type, so the agent handles it like Ollama's.
    message = ChatCompletionMessage.model_validate({
        "role": "assistant",
        "content": "".join(block["text"] for block in blocks if "text" in block) or None,
        "tool_calls": tool_calls or None,
    })

    return SimpleNamespace(choices=[SimpleNamespace(message=message)])


class BedrockChatClient:
    def __init__(self, settings: Settings, client=None) -> None:
        import boto3
        from botocore.config import Config

        self.model = settings.bedrock_model_id
        self.timeout_seconds = settings.llm_timeout_seconds

        # Credentials: the EC2 instance role on the server, `aws login` locally.
        # Tests pass a fake client instead.
        self.client = client or boto3.client(
            "bedrock-runtime",
            region_name=settings.aws_region,  # boto3 itself ignores AWS_REGION
            config=Config(
                read_timeout=self.timeout_seconds,
                retries={"total_max_attempts": 1},  # no retries, like Ollama
            ),
        )

    def complete(self, messages: list[dict], tools: list[dict] | None = None):
        from botocore.exceptions import ReadTimeoutError

        with timed("llm"):
            try:
                response = self.client.converse(
                    modelId=self.model, **to_converse(messages, tools)
                )
            except ReadTimeoutError as exc:
                # The API turns TimeoutError into a 504.
                raise TimeoutError(
                    f"LLM call took longer than {self.timeout_seconds} s"
                ) from exc

        return from_converse(response)