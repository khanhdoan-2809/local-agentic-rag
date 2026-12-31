"""Request and response bodies that both APIs use for login."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class LoginRequest(BaseModel):
    # PostgreSQL text can't hold a NUL character.
    email: str = Field(min_length=1, max_length=254, pattern=r"^[^\x00]+$")
    password: str = Field(min_length=1, max_length=1024)


class AccessTokenResponse(BaseModel):
    access_token: str = Field(description="Send it as `Authorization: Bearer <token>`")
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = Field(description="Seconds")


class PasswordTokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=1, max_length=200, description="From an admin. Works once")
    new_password: str = Field(max_length=1024, description="15 to 128 characters")


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(max_length=1024, description="15 to 128 characters")


class ProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str | None
    role: Literal["user", "admin"]
