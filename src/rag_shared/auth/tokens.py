from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import jwt

ALGORITHM = "HS256"
ISSUER = "local-agentic-rag"
MIN_SECRET_BYTES = 32


@dataclass(frozen=True, slots=True)
class TokenClaims:
    user_id: uuid.UUID
    session_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class AccessTokens:
    """Creates and reads the signed tokens of one API."""

    secret: str = field(repr=False)
    audience: str
    lifetime: timedelta = timedelta(minutes=15)

    def __post_init__(self) -> None:
        if len(self.secret.encode()) < MIN_SECRET_BYTES:
            raise ValueError(f"JWT_SECRET must have at least {MIN_SECRET_BYTES} bytes")

    def create(self, user_id: uuid.UUID, session_id: uuid.UUID) -> str:
        now = datetime.now(timezone.utc)

        return jwt.encode(
            {
                "iss": ISSUER,
                "aud": self.audience,
                "sub": str(user_id),
                "sid": str(session_id),
                "iat": now,
                "exp": now + self.lifetime,
            },
            self.secret,
            algorithm=ALGORITHM,
        )

    def read(self, token: str) -> TokenClaims | None:
        """None when the token is forged, expired or not meant for this API."""

        try:
            claims = jwt.decode(
                token,
                self.secret,
                algorithms=[ALGORITHM],
                issuer=ISSUER,
                audience=self.audience,
                leeway=30,  # seconds, for clocks that differ a little
                options={"require": ["iss", "aud", "sub", "sid", "iat", "exp"]},
            )

            return TokenClaims(uuid.UUID(str(claims["sub"])), uuid.UUID(str(claims["sid"])))
        except (jwt.InvalidTokenError, ValueError):
            return None


def new_refresh_token() -> str:
    return secrets.token_urlsafe(32)


def hash_refresh_token(token: str) -> str:
    """What the database keeps, also of password tokens. A fast hash is safe: nobody can guess 256 random bits."""

    return hashlib.sha256(token.encode()).hexdigest()
