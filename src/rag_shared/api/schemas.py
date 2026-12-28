"""Request and response bodies that both APIs use for login."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    # PostgreSQL text can't hold a NUL character.
    email: str = Field(min_length=1, max_length=254, pattern=r"^[^\x00]+$")
    password: str = Field(min_length=1, max_length=1024)


class AccessTokenResponse(BaseModel):
    access_token: str = Field(description="Send it as `Authorization: Bearer <token>`")
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = Field(description="Seconds")
