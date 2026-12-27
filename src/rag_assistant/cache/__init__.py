"""Caching for the RAG app.

backends.py    - TTLCache (memory), RedisCache, and the factory that picks one
fail_fast.py   - skips Redis while it is down
serializers.py - bytes <-> Python values for Redis
embedder.py    - CachedEmbedder, wraps the embedding model
versions.py    - version numbers in the Redis keys, and when to raise them
"""

from .backends import (
    Cache,
    RedisCache,
    TTLCache,
    create_cache,
    create_redis_client,
    make_key,
)
from .embedder import CachedEmbedder
from .serializers import (
    dump_answer,
    dump_principal,
    dump_vector,
    load_answer,
    load_principal,
    load_vector,
)
from .versions import ANSWER_NAMESPACE, AUTH_NAMESPACE, EMBEDDING_NAMESPACE

__all__ = [
    "ANSWER_NAMESPACE",
    "AUTH_NAMESPACE",
    "EMBEDDING_NAMESPACE",
    "Cache",
    "CachedEmbedder",
    "RedisCache",
    "TTLCache",
    "create_cache",
    "create_redis_client",
    "dump_answer",
    "dump_principal",
    "dump_vector",
    "load_answer",
    "load_principal",
    "load_vector",
    "make_key",
]
