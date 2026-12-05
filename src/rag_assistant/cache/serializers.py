from __future__ import annotations

import dataclasses
import json

import numpy as np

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