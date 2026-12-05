"""Caching for the RAG app.

backends.py    - TTLCache (memory), RedisCache, and the factory that picks one
serializers.py - bytes <-> Python values for Redis
embedder.py    - CachedEmbedder, wraps the embedding model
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
from .serializers import dump_answer, dump_vector, load_answer, load_vector

__all__ = [
    "Cache",
    "CachedEmbedder",
    "RedisCache",
    "TTLCache",
    "create_cache",
    "create_redis_client",
    "dump_answer",
    "dump_vector",
    "load_answer",
    "load_vector",
    "make_key",
]
