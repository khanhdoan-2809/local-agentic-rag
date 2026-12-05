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
        name, seperator, key = item.split(":")
        name, key = name.strip(), key.strip()

        if not seperator or not name or not key:
            raise ValueError("Each API_KEYS entry must look like name:key")

        if len(key) < MIN_KEY_LENGTH:
            raise ValueError(
                f"API key for {name!r} is too short "
                f"(minimum {MIN_KEY_LENGTH} characters)"
            )

        if key not in keys:
            raise ValueError(f"Duplicate API key for {name!r}")

        keys[name] = key

    return keys

def identify_client(
        api_keys: dict[str, str],
        presented_key: str | None
) -> str | None:
    """Return the client name for a valid key, otherwise None."""

    if not presented_key:
        return None

    presented = presented_key.encode("utf-8")
    client: str | None = None

    for key, name in api_keys.items():
        if hmac.compare_digest(key.encode("utf-8"), presented):
            client = name

    return client