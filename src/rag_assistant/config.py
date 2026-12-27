from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
LLM_PROVIDERS = ("ollama", "bedrock")
# Where ingest jobs run: a thread in the API, or a separate worker process.
INGEST_WORKERS = ("thread", "external")

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")

CHUNK_BY_VALUES = ("words", "article")

def _path_from_env(name: str, default: str) -> Path:
    value = Path(os.getenv(name, default)).expanduser()
    return value if value.is_absolute() else (PROJECT_ROOT / value).resolve()


def _int_from_env(name: str, default: int, minimum: int = 1) -> int:
    raw = os.getenv(name)

    try:
        value = int(raw) if raw is not None else default
    except ValueError as exc:
        raise ValueError(
            f"{name} must be an integer; received {raw!r}"
        ) from exc

    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")

    return value


def _bool_from_env(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()

    if not raw:
        return default

    if raw in ("1", "true", "yes", "on"):
        return True

    if raw in ("0", "false", "no", "off"):
        return False

    raise ValueError(f"{name} must be true or false; received {raw!r}")


def _keep_alive_from_env(default: str = "-1") -> str:
    """
    LLM_KEEP_ALIVE as the duration Ollama expects, e.g. "-1s" or "30m".

    A bare number means seconds (like Ollama's own setting): -1 = forever.
    Empty = send nothing, so Ollama uses its default (5 minutes).
    """

    raw = os.getenv("LLM_KEEP_ALIVE", default).strip()

    if not raw:
        return ""

    if re.fullmatch(r"-?\d+", raw):
        return f"{raw}s"

    if re.fullmatch(r"-?\d+(ms|s|m|h)", raw):
        return raw

    raise ValueError(
        "LLM_KEEP_ALIVE must be seconds (-1 = forever) or a duration "
        f"like 30m or 24h; received {raw!r}"
    )

def _llm_provider_from_env(default: str = "ollama") -> str:
    value = os.getenv("LLM_PROVIDER", default).strip().lower()

    if value not in LLM_PROVIDERS:
        raise ValueError(
            f"LLM_PROVIDER must be one of {', '.join(LLM_PROVIDERS)}; received {value!r}"
        )

    return value

def _ingest_worker_from_env(default: str = "thread") -> str:
    value = os.getenv("INGEST_WORKER", default).strip().lower()

    if value not in INGEST_WORKERS:
        raise ValueError(
            f"INGEST_WORKER must be one of {', '.join(INGEST_WORKERS)}; received {value!r}"
        )

    return value


def _chunk_by_from_env(default: str = "article") -> str:
    value = os.getenv("CHUNK_BY", default).strip().lower()

    if value not in CHUNK_BY_VALUES:
        raise ValueError(
            f"CHUNK_BY must be one of {', '.join(CHUNK_BY_VALUES)}; received {value!r}"
        )

    return value


def _log_level_from_env(default: str = "INFO") -> str:
    value = os.getenv("LOG_LEVEL", default).strip().upper()

    if value not in LOG_LEVELS:
        raise ValueError(
            f"LOG_LEVEL must be one of {', '.join(LOG_LEVELS)}; received {value!r}"
        )

    return value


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
    """Application configuration, read from environment variables / .env."""

    ollama_base_url: str
    ollama_api_key: str
    ollama_model: str
    embedding_model: str
    embedding_dimension: int
    embedding_batch_size: int
    reranker_model: str
    chroma_path: Path
    chroma_collection: str
    documents_path: Path
    chunk_words: int
    chunk_overlap_words: int
    dense_top_k: int
    bm25_top_k: int
    rerank_candidates: int
    final_top_k: int
    max_agent_tool_calls: int
    max_history_messages: int
    llm_timeout_seconds: int

    # words: fixed-size chunks, page by page.
    # article: laws are split by article (Điều); other files still by words.
    chunk_by: str = "article"

    # Torch CPU threads for the embedding model. 0 = every logical core.
    # Keep uvicorn workers x threads <= cores, or threads fight each other.
    embedding_threads: int = 0

    # Whole-request time budget for /api/chat (all LLM calls together).
    request_timeout_seconds: int = 180

    # How long Ollama keeps the chat model in memory after each request,
    # sent with every call. "-1s" = forever: no cold start after idle time.
    llm_keep_alive: str = "-1s"

    # Load the chat, embedding and reranker models when the API starts,
    # so the first question does not pay for loading them.
    warmup_on_startup: bool = True

    # Cache. Empty redis_url = in-memory caches (tests, quick local runs).
    redis_url: str = ""
    embedding_cache_size: int = 2048
    embedding_cache_ttl_seconds: int = 7 * 24 * 3600
    answer_cache_size: int = 256
    # Safe to keep long: the key changes when the documents, models, prompt or search settings change.
    answer_cache_ttl_seconds: int = 7 * 24 * 3600
    # Chat history lives in Redis when redis_url is set. A session nobody used
    # for this long is deleted.
    session_ttl_seconds: int = 24 * 3600
    # Login checks kept in the cache. 0 = off: every request asks PostgreSQL.
    auth_cache_ttl_seconds: int = 0

    database_url: str = field(default="", repr=False)
    # Each API has its own, so neither can sign tokens for the other.
    jwt_secret: str = field(default="", repr=False)
    # The portal's address. Only the admin API uses it.
    admin_origin: str = ""

    rate_limit_per_minute: int = 0

    # Capacity. Chats running at once in THIS process; one more gets a fast
    # 503 instead of waiting. Keeps long LLM calls from taking every thread in
    # the server's pool (40). 0 = no limit.
    max_concurrent_chats: int = 8
    # Ingest jobs waiting in the queue. One more gets a 503 + Retry-After:
    # the queue cannot grow without limit (Redis memory, wait times). 0 = no limit.
    max_queued_jobs: int = 20
    # thread: the API runs ingest jobs itself, in one background thread.
    # external: a separate `local-rag worker` process does (needs Redis).
    ingest_worker: str = "thread"

    # Observability.
    log_level: str = "INFO"
    # Port of the external worker's own /metrics (job counters and durations;
    # Prometheus scrapes worker:9101). 0 = off. Not used in thread mode: the
    # API's /metrics already has them.
    worker_metrics_port: int = 9101

    # Chat LLM: "ollama" (local) or "bedrock" (AWS). Embeddings stay local.
    llm_provider: str = "ollama"
    aws_region: str = ""
    bedrock_model_id: str = ""

    @property
    def chat_model(self) -> str:
        if self.llm_provider == "bedrock":
            return self.bedrock_model_id
        return self.ollama_model

    @classmethod
    def from_env(cls) -> Settings:
        chunk_words = _int_from_env("CHUNK_WORDS", 180)
        chunk_overlap_words = _int_from_env("CHUNK_OVERLAP_WORDS", 35, minimum=0)
        llm_provider = _llm_provider_from_env()
        aws_region = os.getenv("AWS_REGION", "").strip()
        bedrock_model_id = os.getenv("BEDROCK_MODEL_ID", "").strip()

        if llm_provider == "bedrock" and not (aws_region and bedrock_model_id):
            raise ValueError("LLM_PROVIDER=bedrock needs AWS_REGION and BEDROCK_MODEL_ID")

        if chunk_overlap_words >= chunk_words:
            raise ValueError("CHUNK_OVERLAP_WORDS must be smaller than CHUNK_WORDS")

        return cls(
            ollama_base_url=os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1"),
            ollama_api_key=os.getenv("OLLAMA_API_KEY", "ollama"),
            ollama_model=os.getenv("OLLAMA_MODEL", "qwen2.5:7b"),
            # Multilingual models, so Vietnamese questions and documents work.
            embedding_model=os.getenv("EMBEDDING_MODEL", "BAAI/bge-m3"),
            embedding_dimension=_int_from_env("EMBEDDING_DIMENSION", 1024),
            embedding_batch_size=_int_from_env("EMBEDDING_BATCH_SIZE", 32),
            embedding_threads=_int_from_env("EMBEDDING_THREADS", 0, minimum=0),
            reranker_model=os.getenv(
                "RERANKER_MODEL", "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"
            ),
            chroma_path=_path_from_env("CHROMA_PATH", "data/chroma"),
            # A new embedding model needs its own collection (vectors cannot be mixed).
            chroma_collection=os.getenv("CHROMA_COLLECTION", "knowledge_base_bge_m3"),
            documents_path=_path_from_env("DOCUMENTS_PATH", "data/documents"),
            chunk_words=chunk_words,
            chunk_overlap_words=chunk_overlap_words,
            chunk_by=_chunk_by_from_env(),
            dense_top_k=_int_from_env("DENSE_TOP_K", 20),
            bm25_top_k=_int_from_env("BM25_TOP_K", 20),
            rerank_candidates=_int_from_env("RERANK_CANDIDATES", 30),
            final_top_k=_int_from_env("FINAL_TOP_K", 6),
            max_agent_tool_calls=_int_from_env("MAX_AGENT_TOOL_CALLS", 3),
            max_history_messages=_int_from_env("MAX_HISTORY_MESSAGES", 10),
            llm_timeout_seconds=_int_from_env("LLM_TIMEOUT_SECONDS", 120),
            request_timeout_seconds=_int_from_env("REQUEST_TIMEOUT_SECONDS", 180),
            llm_keep_alive=_keep_alive_from_env(),
            warmup_on_startup=_bool_from_env("WARMUP_ON_STARTUP", True),
            redis_url=os.getenv("REDIS_URL", ""),
            embedding_cache_size=_int_from_env("EMBEDDING_CACHE_SIZE", 2048),
            embedding_cache_ttl_seconds=_int_from_env(
                "EMBEDDING_CACHE_TTL_SECONDS", 7 * 24 * 3600, minimum=0
            ),
            # 0 turns the answer cache off.
            answer_cache_size=_int_from_env("ANSWER_CACHE_SIZE", 256, minimum=0),
            answer_cache_ttl_seconds=_int_from_env(
                "ANSWER_CACHE_TTL_SECONDS", 7 * 24 * 3600, minimum=0
            ),
            session_ttl_seconds=_int_from_env("SESSION_TTL_SECONDS", 24 * 3600, minimum=60),
            auth_cache_ttl_seconds=_int_from_env("AUTH_CACHE_TTL_SECONDS", 0, minimum=0),
            database_url=os.getenv("DATABASE_URL", "").strip(),
            jwt_secret=os.getenv("JWT_SECRET", "").strip(),
            admin_origin=_admin_origin_from_env(),
            rate_limit_per_minute=_int_from_env("RATE_LIMIT_PER_MINUTE", 0, minimum=0),
            max_concurrent_chats=_int_from_env("MAX_CONCURRENT_CHATS", 8, minimum=0),
            max_queued_jobs=_int_from_env("MAX_QUEUED_JOBS", 20, minimum=0),
            ingest_worker=_ingest_worker_from_env(),
            log_level=_log_level_from_env(),
            worker_metrics_port=_int_from_env("WORKER_METRICS_PORT", 9101, minimum=0),
            llm_provider=llm_provider,
            aws_region=aws_region,
            bedrock_model_id=bedrock_model_id,
        )