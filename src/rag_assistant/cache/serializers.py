from __future__ import annotations

import dataclasses
import json
import uuid

import numpy as np

from rag_shared.auth.permissions import Principal, Role

from ..models import RetrievedChunk


def dump_vector(vector: np.ndarray) -> bytes:

    return np.asarray(vector, dtype=np.float32).tobytes()


def load_vector(raw: bytes) -> np.ndarray:

    return np.frombuffer(raw, dtype=np.float32)


def dump_answer(value: tuple[str, tuple[RetrievedChunk, ...]]) -> str:

    answer, sources = value

    return json.dumps(
        {
            "answer": answer,
            "sources": [dataclasses.asdict(source) for source in sources],
        }
    )


def load_answer(raw: bytes) -> tuple[str, tuple[RetrievedChunk, ...]]:

    data = json.loads(raw)

    return (
        data["answer"],
        tuple(RetrievedChunk(**source) for source in data["sources"]),
    )


def dump_principal(principal: Principal) -> str:

    return json.dumps(
        {
            "user_id": str(principal.user_id),
            "session_id": str(principal.session_id),
            "role": principal.role,
        }
    )


def load_principal(raw: bytes) -> Principal:

    data = json.loads(raw)

    return Principal(
        user_id=uuid.UUID(data["user_id"]),
        session_id=uuid.UUID(data["session_id"]),
        role=Role(data["role"]),
    )
