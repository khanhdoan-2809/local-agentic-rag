"""GET /conversations: the caller's recent conversations."""

from __future__ import annotations

from fastapi import APIRouter
from redis.exceptions import RedisError

from rag_shared.api.errors import ApiError, ErrorCode, error_responses

from .. import dependencies
from ..dependencies import Authenticated
from ..schemas import ConversationListResponse

# Sent with a 503 when the chat history (Redis) is unreachable.
HISTORY_RETRY_AFTER_SECONDS = 10
PREVIEW_CHARS = 100

router = APIRouter()

@router.get(
    "/conversations",
    response_model=ConversationListResponse,
    responses=error_responses(
        {503: [ErrorCode.HISTORY_UNAVAILABLE, ErrorCode.DATABASE_UNAVAILABLE]}
    ),
)
def list_conversations(client: Authenticated) -> dict:

    memory = dependencies.get_application().agent.memory

    try:
        conversations = memory.list_sessions(client)
    except RedisError as exc:
        raise ApiError(
            status_code=503,
            code=ErrorCode.HISTORY_UNAVAILABLE,
            detail="Chat history unavailable. Retry shortly.",
            headers={"Retry-After": str(HISTORY_RETRY_AFTER_SECONDS)},
        ) from exc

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