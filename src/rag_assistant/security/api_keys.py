"""API-key authentication: parse configured keys and identify the caller."""

from __future__ import annotations

import hmac

MIN_KEY_LENGTH = 16


def parse_api_keys(raw: str) -> dict[str, str]:
    """
    Parse API_KEYS="alice:key1,bob:key2" into {"key1": "alice", "key2": "bob"}.

    The name identifies the client in logs and chat sessions.
    Raises ValueError on bad config, so a typo fails at startup, not at request time.
    """

    keys: dict[str, str] = {}

    for item in raw.split(","):

        item = item.strip()

        if not item:
            continue

        # partition (not split) always returns 3 parts, even without ":".
        name, separator, key = item.partition(":")
        name, key = name.strip(), key.strip()

        if not separator or not name or not key:
            raise ValueError("Each API_KEYS entry must look like name:key")

        if len(key) < MIN_KEY_LENGTH:
            raise ValueError(
                f"API key for {name!r} is too short "
                f"(minimum {MIN_KEY_LENGTH} characters)"
            )

        if key in keys:
            raise ValueError(f"Duplicate API key for {name!r}")

        # Look up by KEY, return the NAME. Reversing this would let
        # anyone use the client name as the password.
        keys[key] = name

    return keys


def identify_client(
    api_keys: dict[str, str],
    presented_key: str | None,
) -> str | None:
    """Return the client name for a valid key, otherwise None."""

    if not presented_key:
        return None

    presented = presented_key.encode("utf-8")
    client: str | None = None

    # compare_digest takes the same time whether the first or last character
    # differs, so an attacker can't guess a key one character at a time.
    # We also check every key instead of stopping early, for the same reason.
    for key, name in api_keys.items():
        if hmac.compare_digest(key.encode("utf-8"), presented):
            client = name

    return client