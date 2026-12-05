from __future__ import annotations

from functools import lru_cache

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from .application import Application


app = FastAPI(
    title="Local Agentic RAG API",
    description=(
        "Local document search and grounded chat "
        "powered by Ollama."
    ),
    version="0.1.0",
)


@lru_cache(maxsize=1)
def get_application() -> Application:

    return Application()


class ChatRequest(BaseModel):

    message: str = Field(
        min_length=1,
        max_length=4000
    )

    session_id: str | None = Field(
        default=None,
        max_length=100
    )


class IngestRequest(BaseModel):

    relative_path: str = Field(
        default=".",
        max_length=500
    )


@app.get("/health")
def health() -> dict:

    application = get_application()

    return {
        "status": "ok",
        "indexed_chunks": application.store.count(),
        "embedding_model": (
            application.settings.embedding_model
        ),
        "chat_model": (
            application.settings.ollama_model
        ),
    }


@app.post("/api/ingest")
def ingest(
    request: IngestRequest
) -> dict:

    application = get_application()

    root = application.settings.documents_path.resolve()

    target = (
        root / request.relative_path
    ).resolve()

    if target != root and root not in target.parents:

        raise HTTPException(
            status_code=400,
            detail="Path must be inside data/documents"
        )

    try:

        summary = application.ingestion.ingest(
            target
        )

        return {
            **summary,
            "indexed_chunks_total": (
                application.store.count()
            )
        }

    except FileNotFoundError as exc:

        raise HTTPException(
            status_code=404,
            detail="Document path was not found"
        ) from exc

    except Exception as exc:

        raise HTTPException(
            status_code=500,
            detail=str(exc)
        ) from exc


@app.post("/api/chat")
def chat(
    request: ChatRequest
) -> dict:

    application = get_application()

    try:

        result = application.agent.run(
            request.message,
            request.session_id
        )

        return {
            "answer": result.answer,

            "session_id": result.session_id,

            "activities": [
                {
                    "action": item.action,
                    "query": item.query,
                    "result_count": item.result_count,
                    "detail": item.detail,
                }
                for item in result.activities
            ],

            "sources": [
                {
                    "chunk_id": item.chunk_id,
                    "source": item.source,
                    "page": item.page,
                    "score": item.score,
                }
                for item in result.sources
            ],
        }

    except ValueError as exc:

        raise HTTPException(
            status_code=400,
            detail=str(exc)
        ) from exc

    except Exception as exc:

        raise HTTPException(
            status_code=502,
            detail=f"Local RAG request failed: {exc}"
        ) from exc