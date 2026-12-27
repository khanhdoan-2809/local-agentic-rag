"""
Request and response bodies: the data part of the API contract.

Requests are validated before the endpoint runs (422 if invalid). Responses
are filtered through these models, so a new internal field cannot leak out,
and a removed one fails loudly. Errors are in api/errors.py.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):

    message: str = Field(
        min_length=1,
        max_length=4000
    )

    session_id: str | None = Field(
        default=None,
        max_length=100
    )


class IngestRequest(BaseModel):

    relative_path: str = Field(
        default=".",
        max_length=500
    )


class ActivityResponse(BaseModel):
    action: str
    query: str
    result_count: int
    detail: str


class SourceResponse(BaseModel):
    chunk_id: str
    source: str
    page: int = Field(description="0 when the file has no pages")
    score: float


class ChatResponse(BaseModel):
    answer: str
    session_id: str = Field(description="Send it back to continue the conversation")
    activities: list[ActivityResponse]
    sources: list[SourceResponse]


class JobResponse(BaseModel):
    id: str
    relative_path: str
    status: Literal["queued", "running", "done", "failed"]
    attempts: int
    created_at: float = Field(description="Unix time, like the other times")
    started_at: float | None
    finished_at: float | None
    result: dict[str, int] | None = Field(description="Set when status is done")
    error: str | None = Field(description="Set when status is failed")


class ConversationResponse(BaseModel):
    session_id: str = Field(description="Send it to POST /chat to continue the conversation")
    last_question: str = Field(description="The first 100 characters")
    updated_at: float = Field(description="Unix time of the last turn")


class ConversationListResponse(BaseModel):
    conversations: list[ConversationResponse]


class LoginRequest(BaseModel):
    # PostgreSQL text can't hold a NUL character.
    email: str = Field(min_length=1, max_length=254, pattern=r"^[^\x00]+$")
    password: str = Field(min_length=1, max_length=1024)


class AccessTokenResponse(BaseModel):
    access_token: str = Field(description="Send it as `Authorization: Bearer <token>`")
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = Field(description="Seconds")


class LoginResponse(AccessTokenResponse):
    refresh_token: str = Field(
        description="Trade it at POST /auth/refresh for a new pair. Works once: "
        "a second use ends the login"
    )
    refresh_expires_in: int = Field(description="Seconds")


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=1, max_length=200)
