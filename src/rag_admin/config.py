from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

from rag_shared.config import int_from_env, log_level_from_env


def _admin_origin_from_env() -> str:
    """Exactly what a browser sends as `Origin`: no path, and no slash at the end."""

    value = os.getenv("ADMIN_ORIGIN", "").strip().lower()

    if value and not re.fullmatch(r"https?://[^/?#\s]+", value):
        raise ValueError(
            "ADMIN_ORIGIN must be a scheme and a host, like https://admin.example.com; "
            f"received {value!r}"
        )

    return value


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
            admin_origin=_admin_origin_from_env(),
            login_rate_limit_per_minute=int_from_env(
                "LOGIN_RATE_LIMIT_PER_MINUTE", 10, minimum=0
            ),
            setup_token_hours=int_from_env("SETUP_TOKEN_HOURS", 24),
            log_level=log_level_from_env(),
        )
