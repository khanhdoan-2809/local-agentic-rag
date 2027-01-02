"""/conversations: the caller's recent conversations: list, read and delete them."""

from __future__ import annotations

import logging
from dataclasses import asdict

from fastapi import APIRouter
from redis.exceptions import RedisError

from rag_shared.api.errors import ApiError, ErrorCode, error_responses
from rag_shared.observability import log_fields

from .. import dependencies
from ..dependencies import Authenticated
from ..schemas import ConversationListResponse, ConversationTurnsResponse

# Sent with a 503 when the chat history (Redis) is unreachable.
HISTORY_RETRY_AFTER_SECONDS = 10
PREVIEW_CHARS = 100

UNAVAILABLE = [ErrorCode.HISTORY_UNAVAILABLE, ErrorCode.DATABASE_UNAVAILABLE]

ONE_CONVERSATION = error_responses({404: [ErrorCode.CONVERSATION_NOT_FOUND], 503: UNAVAILABLE})

logger = logging.getLogger(__name__)

router = APIRouter()


def _history_unavailable() -> ApiError:
    return ApiError(
        status_code=503,
        code=ErrorCode.HISTORY_UNAVAILABLE,
        detail="Chat history unavailable. Retry shortly.",
        headers={"Retry-After": str(HISTORY_RETRY_AFTER_SECONDS)},
    )


def _not_found() -> ApiError:
    return ApiError(
        status_code=404,
        code=ErrorCode.CONVERSATION_NOT_FOUND,
        detail="No such conversation, or it has expired",
    )


@router.get(
    "/conversations",
    response_model=ConversationListResponse,
    responses=error_responses({503: UNAVAILABLE}),
)
def list_conversations(client: Authenticated) -> dict:

    memory = dependencies.get_application().agent.memory

    try:
        conversations = memory.list_sessions(client)
    except RedisError as exc:
        raise _history_unavailable() from exc

    return {
        "conversations": [
            {
                "session_id": item.session_id,
                "last_question": item.last_question[:PREVIEW_CHARS],
                "updated_at": item.updated_at,
            }
            for item in conversations
        ]
    }


@router.get(
    "/conversations/{session_id}",
    response_model=ConversationTurnsResponse,
    responses=ONE_CONVERSATION,
)
def get_conversation(session_id: str, client: Authenticated) -> dict:
    """Its questions and answers. Answers that found nothing are not kept."""

    agent = dependencies.get_application().agent
    # Another user's chat has another key, so it looks like one that never was.
    key = f"{client}:{session_id}"

    try:
        turns = agent.memory.turns(key)
    except RedisError as exc:
        raise _history_unavailable() from exc

    waiting = agent.waiting_question(key)

    if waiting:
        turns.append(waiting)

    if not turns:
        raise _not_found()

    return {
        "session_id": session_id,
        "awaiting_reply": waiting is not None,
        "turns": [
            {
                "question": turn.question,
                "answer": turn.answer,
                "sources": [asdict(source) for source in turn.sources],
            }
            for turn in turns
        ],
    }


@router.delete("/conversations/{session_id}", status_code=204, responses=ONE_CONVERSATION)
def delete_conversation(session_id: str, client: Authenticated) -> None:
    """Its questions and answers, for good."""

    try:
        deleted = dependencies.get_application().agent.delete_chat(f"{client}:{session_id}")
    except RedisError as exc:
        raise _history_unavailable() from exc

    if not deleted:
        raise _not_found()

    logger.info(
        "Conversation deleted", extra=log_fields(client=client, session_id=session_id)
    )
