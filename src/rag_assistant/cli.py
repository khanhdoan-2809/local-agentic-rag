from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

from .application import Application
from .evaluation import evaluate_retrieval


def build_parser() -> argparse.ArgumentParser:

    parser = argparse.ArgumentParser(
        description="Local-first Agentic RAG"
    )

    subparsers = parser.add_subparsers(
        dest="command",
        required=True
    )

    # Ingest command
    ingest_parser = subparsers.add_parser(
        "ingest",
        help="Index local documents"
    )

    ingest_parser.add_argument(
        "--path",
        default=".",
        help=(
            "Path relative to data/documents; "
            "defaults to the full documents folder"
        ),
    )

    # Ask command
    ask_parser = subparsers.add_parser(
        "ask",
        help="Ask a question"
    )

    ask_parser.add_argument(
        "question",
        help="Question to ask"
    )

    ask_parser.add_argument(
        "--session-id",
        default=None,
        help="Optional conversation ID"
    )

    # Evaluation command
    eval_parser = subparsers.add_parser(
        "eval",
        help="Evaluate retrieval against a golden dataset"
    )

    eval_parser.add_argument(
        "--file",
        default="data/evaluation/questions.json",
        help="Path to a JSON evaluation dataset"
    )

    eval_parser.add_argument(
        "--top-k",
        type=int,
        default=6
    )

    return parser


def main() -> None:

    logging.basicConfig(
        level=logging.INFO,
        format=(
            "%(asctime)s %(levelname)s "
            "%(name)s: %(message)s"
        )
    )

    args = build_parser().parse_args()

    app = Application()

    if args.command == "ingest":

        target = (
            app.settings.documents_path
            / args.path
        ).resolve()

        summary = app.ingestion.ingest(
            target
        )

        print(
            json.dumps(
                {
                    **summary,
                    "indexed_chunks_total": (
                        app.store.count()
                    )
                },
                indent=2
            )
        )

    elif args.command == "ask":

        result = app.agent.run(
            args.question,
            args.session_id
        )

        print(result.answer)

        if result.sources:

            print("\nSources:")

            for source in result.sources:

                print(
                    f"- [[{source.chunk_id}]] "
                    f"{source.citation_label()}"
                )

        if result.activities:

            print("\nActivity:")

            for activity in result.activities:

                print(
                    f"- {activity.action}: "
                    f"{activity.query or activity.detail} "
                    f"({activity.result_count} results)"
                )

    elif args.command == "eval":

        report = evaluate_retrieval(
            app.retriever,
            Path(args.file).resolve(),
            top_k=args.top_k,
        )

        print(
            json.dumps(
                report,
                indent=2,
                ensure_ascii=False
            )
        )


if __name__ == "__main__":
    main()