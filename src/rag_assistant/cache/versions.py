"""Version numbers inside the Redis cache keys.

    rag:answer:v1:<index version>:<sha256 of question, prompt, models, settings>
    rag:embedding:v1:<sha256 of model name, text>
    rag:auth:v1:<app>:<session ID>

Nothing is deleted when something changes. The app builds a different key, so
the old entry is never read again, and its TTL removes it later.

Most changes make a new key by themselves: documents, prompt, models, settings
(see AgenticRAG._answer_cache_key). These numbers are for what the code cannot
detect. Raise one by 1 when you change:

- ANSWER_CACHE_VERSION: the fields of RetrievedChunk, dump_answer, or code that
  makes answers different (search, ranking, citations, LLM temperature).
- EMBEDDING_CACHE_VERSION: dump_vector, or how text becomes a vector (a prefix,
  normalization, new weights under the same model name).
- AUTH_CACHE_VERSION: the fields of Principal, or dump_principal.
"""

ANSWER_CACHE_VERSION = 1
EMBEDDING_CACHE_VERSION = 1
AUTH_CACHE_VERSION = 1

ANSWER_NAMESPACE = f"rag:answer:v{ANSWER_CACHE_VERSION}"
EMBEDDING_NAMESPACE = f"rag:embedding:v{EMBEDDING_CACHE_VERSION}"
AUTH_NAMESPACE = f"rag:auth:v{AUTH_CACHE_VERSION}"
