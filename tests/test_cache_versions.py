"""The format version in the Redis keys: rag:answer:v1:..., rag:embedding:v1:...

A key without it lets new code read values that old code wrote.
"""

from __future__ import annotations

import json
import uuid

import numpy as np
import pytest
from fakes import make_settings
from fastapi.testclient import TestClient

from rag_assistant import api
from rag_assistant.application import Application
from rag_assistant.cache import (
    CachedEmbedder,
    RedisCache,
    dump_answer,
    dump_principal,
    dump_vector,
)
from rag_assistant.cache.versions import (
    ANSWER_CACHE_VERSION,
    AUTH_CACHE_VERSION,
    EMBEDDING_CACHE_VERSION,
)
from rag_assistant.models import RetrievedChunk
from rag_shared.auth.permissions import Principal, Role

CHUNK = RetrievedChunk(
    chunk_id="0123456789abcdef01234567",
    text="The maximum loan-to-value ratio is 80 percent.",
    source="loan_policy.md",
    page=2,
    score=0.5,
    title="Loan policy",
)


# Nothing connects here: the client is lazy, and port 1 has no Redis.
NO_REDIS_THERE = "redis://127.0.0.1:1/0"


def test_every_cache_is_in_redis_with_a_version_in_its_keys(tmp_path):
    app = Application(make_settings(tmp_path, redis_url=NO_REDIS_THERE, auth_cache_ttl_seconds=30))

    assert isinstance(app.embedder, CachedEmbedder)
    caches = [app.answer_cache, app.embedder.cache, app.auth_cache]

    assert [(cache.namespace, cache.ttl_seconds) for cache in caches if isinstance(cache, RedisCache)] == [
        (f"rag:answer:v{ANSWER_CACHE_VERSION}", 7 * 24 * 3600),
        (f"rag:embedding:v{EMBEDDING_CACHE_VERSION}", 7 * 24 * 3600),
        (f"rag:auth:v{AUTH_CACHE_VERSION}", 30),
    ]


def test_a_ttl_of_0_turns_a_cache_off(tmp_path):
    # Not "keep forever": Redis never evicts a key without a TTL (volatile-lru).
    app = Application(
        make_settings(
            tmp_path,
            redis_url=NO_REDIS_THERE,
            answer_cache_ttl_seconds=0,
            embedding_cache_ttl_seconds=0,
            auth_cache_ttl_seconds=0,
        )
    )

    assert (app.answer_cache, app.auth_cache) == (None, None)
    assert app.embedder is app.local_embedder


def test_the_api_refuses_to_start_without_redis(monkeypatch, tmp_path):
    settings = make_settings(tmp_path, redis_url="")
    monkeypatch.setattr(api.dependencies, "get_application", lambda: Application(settings))

    with pytest.raises(ValueError, match="REDIS_URL is not set"):
        with TestClient(api.app):
            pass


# These fail when the stored format changes. Then: raise the version in
# cache/versions.py, and update the version and the value here.


def test_a_new_answer_format_needs_a_new_version():
    stored = json.loads(dump_answer(("80%", (CHUNK,))))

    assert (ANSWER_CACHE_VERSION, stored) == (
        1,
        {
            "answer": "80%",
            "sources": [
                {
                    "chunk_id": "0123456789abcdef01234567",
                    "text": "The maximum loan-to-value ratio is 80 percent.",
                    "source": "loan_policy.md",
                    "page": 2,
                    "score": 0.5,
                    "title": "Loan policy",
                }
            ],
        },
    )


def test_a_new_vector_format_needs_a_new_version():
    stored = dump_vector(np.array([1.0, -2.0]))

    assert (EMBEDDING_CACHE_VERSION, stored) == (1, b"\x00\x00\x80?\x00\x00\x00\xc0")


def test_a_new_login_format_needs_a_new_version():
    principal = Principal(uuid.UUID(int=1), uuid.UUID(int=2), Role.ADMIN)

    assert (AUTH_CACHE_VERSION, json.loads(dump_principal(principal))) == (
        1,
        {
            "user_id": "00000000-0000-0000-0000-000000000001",
            "session_id": "00000000-0000-0000-0000-000000000002",
            "role": "admin",
        },
    )
