"""
Login from a web page: /auth/browser/login, /refresh and /logout of both APIs.

The refresh token is only ever in an HttpOnly cookie, which the page's scripts
can't read. The page keeps the access token in memory.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Request, Response

from ..auth.service import TokenPair
from ..auth.tokens import AccessTokens
from .errors import ApiError, ErrorCode, error_responses
from .versioning import V1_PREFIX

PREFIX = "/auth/browser"


def _errors(unauthorized: ErrorCode, codes: dict[int, list[ErrorCode]] | None = None) -> dict:
    return error_responses(
        {
            401: [unauthorized],
            403: [ErrorCode.ORIGIN_NOT_ALLOWED],
            503: [ErrorCode.DATABASE_UNAVAILABLE],
            **(codes or {}),
        }
    )


LOGIN_ERRORS = _errors(
    ErrorCode.INVALID_CREDENTIALS,
    {
        429: [ErrorCode.RATE_LIMITED],
        503: [ErrorCode.SERVER_BUSY, ErrorCode.DATABASE_UNAVAILABLE],
    },
)
REFRESH_ERRORS = _errors(ErrorCode.INVALID_TOKEN, {429: [ErrorCode.RATE_LIMITED]})
LOGOUT_ERRORS = _errors(ErrorCode.INVALID_TOKEN)


def require_origin(request: Request, allowed: str) -> None:
    """
    Browsers send the cookie by themselves, so another website could otherwise
    use these routes in the user's name. Without a setting nobody gets in.
    """

    if not allowed or request.headers.get("Origin") != allowed:
        raise ApiError(
            status_code=403,
            code=ErrorCode.ORIGIN_NOT_ALLOWED,
            detail="Only this app's own page may call this",
        )


@dataclass(frozen=True, slots=True)
class RefreshCookie:
    """Each app needs its own name: on localhost, cookies ignore the port."""

    name: str
    path: str = f"{V1_PREFIX}{PREFIX}"

    def token_response(self, pair: TokenPair, tokens: AccessTokens, response: Response) -> dict:
        response.headers["Cache-Control"] = "no-store"
        response.set_cookie(
            self.name,
            pair.refresh_token,
            max_age=pair.refresh_expires_in,
            path=self.path,
            secure=True,
            httponly=True,
            samesite="strict",
        )

        return {
            "access_token": pair.access_token,
            "expires_in": int(tokens.lifetime.total_seconds()),
        }

    def delete(self, response: Response) -> None:
        response.delete_cookie(
            self.name, path=self.path, secure=True, httponly=True, samesite="strict"
        )
