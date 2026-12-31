"""POST /chat: one question to the agent, answered with its sources."""

from __future__ import annotations

import logging
import uuid
from functools import partial

from fastapi import APIRouter

from rag_shared.api.errors import ApiError, ErrorCode, error_responses
from rag_shared.observability import (
    DeadlineExceeded,
    deadline,
    get_request_id,
    get_timings,
    log_fields,
    record_chat,
    record_chat_failure,
)

from ...agent import InvalidQuestion
from ...usage import LLMUsage, count_into
from .. import dependencies
from ..dependencies import ChatSlot, Client
from ..schemas import ChatRequest, ChatResponse

logger = logging.getLogger("rag_assistant.api")

router = APIRouter()


@router.post(
    "/chat",
    response_model=ChatResponse,
    responses=error_responses(
        {
            400: [ErrorCode.CHAT_REJECTED],
            429: [ErrorCode.RATE_LIMITED],
            502: [ErrorCode.CHAT_FAILED],
            503: [ErrorCode.SERVER_BUSY, ErrorCode.DATABASE_UNAVAILABLE],
            504: [ErrorCode.CHAT_TIMEOUT],
        }
    ),
)
def chat(
    request: ChatRequest,
    client: Client,
    _slot: ChatSlot,
) -> dict:

    application = dependencies.get_application()

    # Sessions are scoped to the user: someone else who guesses or steals
    # this session_id still cannot read this conversation.
    session_id = request.session_id or str(uuid.uuid4())

    timeout_seconds = application.settings.request_timeout_seconds
    usage = LLMUsage()
    record_usage = partial(
        application.usage_log.record, uuid.UUID(client), application.settings.chat_model
    )

    # Another process may have ingested since: reload before answering.
    application.index_sync.ensure_fresh()

    try:

        with count_into(usage), deadline(timeout_seconds):
            result = application.agent.run(
                request.message,
                f"{client}:{session_id}"
            )

    except TimeoutError as exc:
        reason = (
            "request_deadline"
            if isinstance(exc, DeadlineExceeded)
            else "llm_timeout"
        )

        record_chat_failure(reason)
        record_usage("timeout", usage)

        logger.warning(
            "Chat timed out",
            extra=log_fields(
                client=client,
                reason=reason,
                timeout_seconds=timeout_seconds,
                question_chars=len(request.message),
                timings_ms=get_timings(),
            ),
        )

        raise ApiError(
            status_code=504,
            code=ErrorCode.CHAT_TIMEOUT,
            detail=f"Request timed out: {reason} (request_id={get_request_id()})"
        ) from exc

    except InvalidQuestion as exc:

        record_chat_failure("rejected")
        record_usage("rejected", usage)

        logger.warning(
            "Chat rejected",
            extra=log_fields(
                client=client,
                error_type=type(exc).__name__,
                question_chars=len(request.message),
            ),
        )

        raise ApiError(
            status_code=400,
            code=ErrorCode.CHAT_REJECTED,
            detail=str(exc)
        ) from exc

    except Exception as exc:

        record_chat_failure("error")
        record_usage("error", usage)

        logger.error(
            "Chat failed",
            exc_info=True,
            extra=log_fields(
                client=client,
                error_type=type(exc).__name__,
                question_chars=len(request.message),
                timings_ms=get_timings(),
            ),
        )

        # The details are in the log; the caller gets the request ID to find them.
        raise ApiError(
            status_code=502,
            code=ErrorCode.CHAT_FAILED,
            detail=f"Local RAG request failed (request_id={get_request_id()})"
        ) from exc

    actions = [item.action for item in result.activities]
    cache_hit = "answer_cache_hit" in actions

    record_chat(cache_hit)
    record_usage("ok", usage, cache_hit)

    # Lengths and counts only: never the question or answer text.
    logger.info(
        "Chat completed",
        extra=log_fields(
            client=client,
            session_id=session_id,
            question_chars=len(request.message),
            answer_chars=len(result.answer),
            searches=actions.count("search_documents"),
            sources=len(result.sources),
            cache_hit=cache_hit,
            # hit | chat_hit | miss | chat_miss | off | not_checked
            cache_status=result.cache_status,
            awaiting_reply=result.awaiting_reply,
            small_talk="small_talk" in actions,
            timings_ms=get_timings(),
        ),
    )

    return {
        "answer": result.answer,

        "session_id": session_id,

        "awaiting_reply": result.awaiting_reply,

        "activities": [
            {
                "action": item.action,
                "query": item.query,
                "result_count": item.result_count,
                "detail": item.detail,
            }
            for item in result.activities
        ],

        "sources": [
            {
                "chunk_id": item.chunk_id,
                "source": item.source,
                "page": item.page,
                "score": item.score,
            }
            for item in result.sources
        ],
    }
