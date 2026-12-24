"""Compare chunking settings on the golden questions.

Run from the project root (about 5 minutes per setting on a CPU):
    uv run python tools/compare_chunking.py
    uv run python tools/compare_chunking.py words-180-35 article-300-35

Each setting gets its own temporary index, so the real one is never touched.
Settings are compared on the same amount of text (WORD_BUDGET), not the same
number of chunks: six chunks of 300 words would beat six of 120 just by
sending the LLM more.
"""

from __future__ import annotations

import functools
import json
import sys
import tempfile
import time
from pathlib import Path

from rag_assistant.config import Settings
from rag_assistant.evaluation import evaluate_retrieval
from rag_assistant.ingestion import (
    DocumentLoader,
    chunk_by_article,
    chunk_documents,
    normalize_documents,
)
from rag_assistant.retrieval import (
    ChromaStore,
    CrossEncoderReranker,
    HybridRetriever,
    LocalEmbedder,
)

QUESTIONS = Path("data/evaluation/questions.json")
OUTPUT = Path("data/evaluation/runs")
SPLITTERS = {"words": chunk_documents, "article": chunk_by_article}
DEFAULT_RUNS = [
    "words-120-25",
    "words-180-35",
    "words-300-60",
    "article-120-25",
    "article-180-35",
    "article-300-60",
]

# What the agent gets today: FINAL_TOP_K=6 chunks of about 180 words.
WORD_BUDGET = 1150


def main() -> None:
    settings = Settings.from_env()
    embedder = LocalEmbedder(
        settings.embedding_model,
        settings.embedding_dimension,
        settings.embedding_batch_size,
        settings.embedding_threads,
    )
    reranker = CrossEncoderReranker(settings.reranker_model)
    loader = DocumentLoader()
    files = [
        normalize_documents(loader.load(path, settings.documents_path))
        for path in sorted(settings.documents_path.rglob("*.pdf"))
    ]
    OUTPUT.mkdir(parents=True, exist_ok=True)

    print("| Setting | Chunks | Hit | Recall | MRR | Words | Hit@6 | Recall@6 | Hit@2 |")
    print("|---|---|---|---|---|---|---|---|---|", flush=True)

    for name in sys.argv[1:] or DEFAULT_RUNS:
        started = time.perf_counter()
        splitter, size, overlap = name.split("-")
        chunks = [
            chunk
            for pages in files
            for chunk in SPLITTERS[splitter](pages, int(size), int(overlap))
        ]

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            store = ChromaStore(
                path=Path(folder),
                collection_name="compare",
                embedding_model=settings.embedding_model,
                embedding_dimension=settings.embedding_dimension,
            )
            vectors = embedder.embed([chunk.text for chunk in chunks])

            for source in sorted({chunk.source for chunk in chunks}):
                rows = [i for i, chunk in enumerate(chunks) if chunk.source == source]
                store.replace_source(source, [chunks[i] for i in rows], vectors[rows])

            retriever = HybridRetriever(
                store=store,
                embedder=embedder,
                reranker=reranker,
                dense_top_k=settings.dense_top_k,
                bm25_top_k=settings.bm25_top_k,
                rerank_candidates=settings.rerank_candidates,
                # Everything that was reranked: the budget does the cutting.
                final_top_k=settings.rerank_candidates,
            )
            # The three scores below read the same results: search only once.
            retriever.search = functools.cache(retriever.search)

            deep = settings.rerank_candidates
            budget = evaluate_retrieval(retriever, QUESTIONS, deep, WORD_BUDGET)
            six = evaluate_retrieval(retriever, QUESTIONS, 6)
            two = evaluate_retrieval(retriever, QUESTIONS, 2)

        (OUTPUT / f"{name}.json").write_text(
            json.dumps({"budget": budget, "top_6": six}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(
            f"| {name} | {len(chunks)} | {budget[f'hit_rate_at_{deep}']:.0%} "
            f"| {budget[f'recall_at_{deep}']:.0%} | {budget['mrr']:.3f} "
            f"| {budget['mean_words']:.0f} | {six['hit_rate_at_6']:.0%} "
            f"| {six['recall_at_6']:.0%} | {two['hit_rate_at_2']:.0%} |",
            flush=True,
        )
        print(f"{name}: {time.perf_counter() - started:.0f} s", file=sys.stderr, flush=True)


if __name__ == "__main__":
    main()
