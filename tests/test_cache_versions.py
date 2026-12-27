"""The format version in the Redis keys: rag:answer:v1:..., rag:embedding:v1:...

A key without it lets new code read values that old code wrote.
"""

from __future__ import annotations

import json
import uuid

import numpy as np
from fakes import make_settings

from rag_assistant.application import Application
from rag_assistant.auth.permissions import Principal, Role
from rag_assistant.cache import RedisCache, dump_answer, dump_principal, dump_vector
from rag_assistant.cache.versions import (
    ANSWER_CACHE_VERSION,
    AUTH_CACHE_VERSION,
    EMBEDDING_CACHE_VERSION,
)
from rag_assistant.models import RetrievedChunk

CHUNK = RetrievedChunk(
    chunk_id="0123456789abcdef01234567",
    text="The maximum loan-to-value ratio is 80 percent.",
    source="loan_policy.md",
    page=2,
    score=0.5,
    title="Loan policy",
)


def test_both_redis_caches_have_a_version_in_their_keys(tmp_path):
    # Nothing connects here: the client is lazy, and port 1 has no Redis.
    app = Application(make_settings(tmp_path, redis_url="redis://127.0.0.1:1/0"))

    assert isinstance(app.answer_cache, RedisCache)
    assert isinstance(app.embedder.cache, RedisCache)
    assert app.answer_cache.namespace == f"rag:answer:v{ANSWER_CACHE_VERSION}"
    assert app.embedder.cache.namespace == f"rag:embedding:v{EMBEDDING_CACHE_VERSION}"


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
