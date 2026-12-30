"""Score retrieval on the golden questions: Hit@K, Recall@K and MRR.

It scores the index on disk, so ingest first when the code or the documents
changed. Run from the project root (about 1.5 minutes on a CPU):
    uv run python tools/evaluate.py
    uv run python tools/evaluate.py --save data/evaluation/runs/before.json
    uv run python tools/evaluate.py --compare data/evaluation/baseline.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from rag_assistant.application import Application
from rag_assistant.evaluation import compare_reports, evaluate_retrieval

# What can change a retrieval score. Saved with it: a score without its
# settings cannot be reproduced.
EVAL_SETTINGS = (
    "embedding_model",
    "reranker_model",
    "chunk_by",
    "chunk_words",
    "chunk_overlap_words",
    "dense_top_k",
    "bm25_top_k",
    "rerank_candidates",
    "final_top_k",
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Score retrieval on the golden questions")
    parser.add_argument("--file", default="data/evaluation/questions.json", help="The questions")
    parser.add_argument("--top-k", type=int, default=6)
    parser.add_argument(
        "--save",
        metavar="FILE",
        help="Also write the report, with the settings that produced it, to a JSON file",
    )
    parser.add_argument(
        "--compare", metavar="FILE", help="Print only what changed since a saved report"
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    app = Application()

    report = evaluate_retrieval(app.retriever, Path(args.file).resolve(), top_k=args.top_k)
    report["settings"] = {name: getattr(app.settings, name) for name in EVAL_SETTINGS}
    report["index_version"] = app.retriever.index_version
    output = report

    if args.compare:
        before = json.loads(Path(args.compare).read_text(encoding="utf-8"))

        try:
            output = compare_reports(before, report)
        except ValueError as exc:
            raise SystemExit(f"Cannot compare with {args.compare}: {exc}") from None

    if args.save:
        Path(args.save).write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    print(json.dumps(output, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
