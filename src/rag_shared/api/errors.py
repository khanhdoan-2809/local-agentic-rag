"""
One error format for every failure: RFC 9457 "problem details".

    {"type": "about:blank", "title": "Service Unavailable", "status": 503,
     "code": "queue_full", "detail": "Too many ...", "request_id": "..."}

Clients branch on `code`, which is part of the contract: never rename one.
`detail` is for people: its wording may change at any time.

The old /api/... paths keep FastAPI's own format, {"detail": ...}.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from enum import StrEnum
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import (
    http_exception_handler,
    request_validation_exception_handler,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.exc import OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..auth.passwords import PasswordNotAllowed, PasswordsBusy
from ..rate_limit import RateLimitResult
from .versioning import is_legacy

logger = logging.getLogger("rag_shared.api")

PROBLEM_JSON = "application/problem+json"


class ErrorCode(StrEnum):
    INVALID_API_KEY = "invalid_api_key"
    RATE_LIMITED = "rate_limited"
    SERVER_BUSY = "server_busy"
    VALIDATION_FAILED = "validation_failed"

    PATH_NOT_ALLOWED = "path_not_allowed"
    DOCUMENT_NOT_FOUND = "document_not_found"
    QUEUE_FULL = "queue_full"
    QUEUE_UNAVAILABLE = "queue_unavailable"
    JOB_NOT_FOUND = "job_not_found"

    CHAT_REJECTED = "chat_rejected"
    CHAT_TIMEOUT = "chat_timeout"
    CHAT_FAILED = "chat_failed"

    HISTORY_UNAVAILABLE = "history_unavailable"

    # Raised by the framework, not by an endpoint.
    NOT_FOUND = "not_found"
    METHOD_NOT_ALLOWED = "method_not_allowed"
    HTTP_ERROR = "http_error"
    INTERNAL_ERROR = "internal_error"

    INVALID_CREDENTIALS = "invalid_credentials"
    INVALID_TOKEN = "invalid_token"
    PERMISSION_DENIED = "permission_denied"
    ORIGIN_NOT_ALLOWED = "origin_not_allowed"
    DATABASE_UNAVAILABLE = "database_unavailable"

    USER_NOT_FOUND = "user_not_found"
    SESSION_NOT_FOUND = "session_not_found"
    EMAIL_TAKEN = "email_taken"
    LAST_ADMIN = "last_admin"


FRAMEWORK_CODES = {
    404: ErrorCode.NOT_FOUND,
    405: ErrorCode.METHOD_NOT_ALLOWED,
}


class FieldError(BaseModel):
    field: str = Field(description="Where the problem is, e.g. body.message")
    message: str


class Problem(BaseModel):
    """RFC 9457 problem details, plus `code`, `request_id` and `errors`."""

    type: str = "about:blank"
    title: str = Field(description="The HTTP status in words")
    status: int
    code: ErrorCode = Field(
        description="Stable: branch on this. New codes may be added; "
        "for one you don't know, fall back to `status`."
    )
    detail: str = Field(description="For people. The wording may change.")
    request_id: str | None = Field(description="Quote it when reporting a problem")
    errors: list[FieldError] | None = Field(
        default=None, description="Only for validation_failed: one entry per bad field"
    )


class ApiError(HTTPException):
    """An HTTPException with a stable error code. Endpoints raise only this."""

    def __init__(
        self,
        status_code: int,
        code: ErrorCode,
        detail: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(status_code=status_code, detail=detail, headers=headers)
        self.code = code


def not_logged_in(code: ErrorCode, detail: str) -> ApiError:
    return ApiError(
        status_code=401, code=code, detail=detail, headers={"WWW-Authenticate": "Bearer"}
    )


def too_many_requests(limit: RateLimitResult) -> ApiError:
    return ApiError(
        status_code=429,
        code=ErrorCode.RATE_LIMITED,
        detail=f"Rate limit exceeded: {limit.limit} requests per minute",
        headers={"Retry-After": str(limit.retry_after)},
    )


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(StarletteHTTPException, _handle_http_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(OperationalError, _handle_database_down)
    app.add_exception_handler(PoolTimeout, _handle_database_down)
    app.add_exception_handler(PasswordNotAllowed, _handle_password_not_allowed)
    app.add_exception_handler(PasswordsBusy, _handle_passwords_busy)
    app.add_exception_handler(Exception, _handle_crash)


def error_responses(codes: dict[int, list[ErrorCode]]) -> dict[int | str, dict[str, Any]]:
    """OpenAPI docs for an endpoint's errors, plus the ones every endpoint has."""

    everywhere = {
        401: [ErrorCode.INVALID_TOKEN],
        422: [ErrorCode.VALIDATION_FAILED],
        500: [ErrorCode.INTERNAL_ERROR],
    }

    return {
        status: {
            "model": Problem,
            "description": f"{HTTPStatus(status).phrase}: "
            + ", ".join(f"`{code}`" for code in names),
        }
        for status, names in sorted({**everywhere, **codes}.items())
    }


def use_problem_media_type(spec: dict[str, Any]) -> None:
    """FastAPI documents every `model` as application/json: correct it for errors."""

    for operations in spec["paths"].values():
        for operation in operations.values():
            for status, response in operation["responses"].items():
                if status >= "400" and "content" in response:
                    response["content"] = {
                        PROBLEM_JSON: response["content"]["application/json"]
                    }


def _problem(
    request: Request,
    status: int,
    code: ErrorCode,
    detail: str,
    headers: Mapping[str, str] | None = None,
    errors: list[FieldError] | None = None,
) -> JSONResponse:
    problem = Problem(
        title=HTTPStatus(status).phrase,
        status=status,
        code=code,
        detail=detail,
        request_id=getattr(request.state, "request_id", None),
        errors=errors,
    )

    return JSONResponse(
        problem.model_dump(mode="json", exclude_none=True),
        status_code=status,
        headers=dict(headers or {}),
        media_type=PROBLEM_JSON,
    )


async def _handle_http_error(request: Request, exc: Exception) -> Response:
    assert isinstance(exc, StarletteHTTPException)

    if is_legacy(request.url.path):
        return await http_exception_handler(request, exc)

    code = (
        exc.code
        if isinstance(exc, ApiError)
        else FRAMEWORK_CODES.get(exc.status_code, ErrorCode.HTTP_ERROR)
    )

    return _problem(request, exc.status_code, code, str(exc.detail), exc.headers)


async def _handle_validation_error(request: Request, exc: Exception) -> Response:
    assert isinstance(exc, RequestValidationError)

    if is_legacy(request.url.path):
        return await request_validation_exception_handler(request, exc)

    # Field and message only. Pydantic's errors also hold the rejected input,
    # which can be the user's question: don't send it back or let it be logged.
    errors = [
        FieldError(field=".".join(map(str, error["loc"])), message=error["msg"])
        for error in exc.errors()
    ]

    return _problem(
        request,
        422,
        ErrorCode.VALIDATION_FAILED,
        "The request is not valid. See `errors`.",
        errors=errors,
    )


async def _handle_crash(request: Request, exc: Exception) -> Response:
    """A bug. The middleware logged it; the caller gets the ID to find that log."""

    if is_legacy(request.url.path):
        return PlainTextResponse("Internal Server Error", status_code=500)

    # This handler runs outside the logging middleware, which adds the header
    # to every other response.
    request_id = getattr(request.state, "request_id", None)

    return _problem(
        request,
        500,
        ErrorCode.INTERNAL_ERROR,
        "Unexpected error.",
        headers={"X-Request-ID": request_id} if request_id else None,
    )


async def _handle_password_not_allowed(request: Request, exc: Exception) -> Response:
    """Like a validation error: a rule that needs the user's email can't be in the schema."""

    return _problem(
        request,
        422,
        ErrorCode.VALIDATION_FAILED,
        "The request is not valid. See `errors`.",
        errors=[FieldError(field="body.new_password", message=str(exc))],
    )


async def _handle_passwords_busy(request: Request, exc: Exception) -> Response:
    logger.warning("Login refused: too many password checks at once")

    error = ApiError(
        status_code=503,
        code=ErrorCode.SERVER_BUSY,
        detail="Too many logins at once. Retry shortly.",
        headers={"Retry-After": "5"},
    )
    return await _handle_http_error(request, error)


async def _handle_database_down(request: Request, exc: Exception) -> Response:
    logger.warning("Database unavailable", exc_info=exc)

    error = ApiError(
        status_code=503,
        code=ErrorCode.DATABASE_UNAVAILABLE,
        detail="Database unavailable. Retry shortly.",
        headers={"Retry-After": "10"},
    )
    return await _handle_http_error(request, error)
