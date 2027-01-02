from __future__ import annotations

import os
from dataclasses import dataclass, field

from rag_shared.config import int_from_env, log_level_from_env, origin_from_env


@dataclass(frozen=True, slots=True)
class Settings:
    """What the admin project reads from environment variables / .env."""

    database_url: str = field(repr=False)
    # Not the one of the chat API, so neither can sign tokens for the other.
    jwt_secret: str = field(repr=False)
    # The portal's address.
    admin_origin: str
    # Per address, for the login and password endpoints. 0 = off.
    login_rate_limit_per_minute: int
    # How long a new user has to choose a password.
    setup_token_hours: int
    log_level: str

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            database_url=os.getenv("DATABASE_URL", "").strip(),
            jwt_secret=os.getenv("JWT_SECRET", "").strip(),
            admin_origin=origin_from_env("ADMIN_ORIGIN"),
            login_rate_limit_per_minute=int_from_env(
                "LOGIN_RATE_LIMIT_PER_MINUTE", 10, minimum=0
            ),
            setup_token_hours=int_from_env("SETUP_TOKEN_HOURS", 24),
            log_level=log_level_from_env(),
        )
