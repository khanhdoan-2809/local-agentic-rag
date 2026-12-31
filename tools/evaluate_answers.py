"""Ask the agent the golden questions and score its answers.

It calls the real chat model: about a minute per question with Ollama on a
CPU, and it costs money on Bedrock. It uses the index on disk, but no answer
cache and no chat history. Run from the project root:
    uv run python tools/evaluate_answers.py --ids law-car tt39-age
    uv run python tools/evaluate_answers.py --save data/evaluation/runs/answers.json
    uv run python tools/evaluate_answers.py --compare data/evaluation/answer-baseline.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from evaluate import EVAL_SETTINGS

from rag_assistant.agent import AgenticRAG
from rag_assistant.agent.rag_agent import ANSWER_SETTINGS
from rag_assistant.answer_evaluation import (
    NoHistory,
    NoPauses,
    check_comparable,
    compare_answer_reports,
    evaluate_answers,
)
from rag_assistant.application import Application


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Score the agent's answers")
    parser.add_argument("--file", default="data/evaluation/questions.json", help="The questions")
    parser.add_argument("--ids", nargs="+", default=[], help="Ask only these questions")
    parser.add_argument("--repeats", type=int, default=1, help="Ask each question N times")
    parser.add_argument(
        "--save",
        metavar="FILE",
        help="Also write every answer, with the settings that produced it, to a JSON file",
    )
    parser.add_argument(
        "--compare", metavar="FILE", help="Print only what changed since a saved report"
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    questions = Path(args.file).resolve()
    before = None

    if args.compare:  # checked first: a wrong file must not cost a run of an hour
        before = json.loads(Path(args.compare).read_text(encoding="utf-8"))

        try:
            check_comparable(before, questions, args.ids)
        except ValueError as exc:
            raise SystemExit(f"Cannot compare with {args.compare}: {exc}") from exc

    app = Application()

    if app.retriever.chunk_count == 0:
        raise SystemExit("The index is empty: ingest the documents first")

    app.warm_up()  # so the first question is not timed with the models loading

    agent = AgenticRAG(
        settings=app.settings,
        retriever=app.retriever,
        llm=app.agent.llm,
        memory=NoHistory(),
        paused=NoPauses() if app.settings.ask_user else None,
    )

    def show(row: dict) -> None:
        mark = "pass" if row["passed"] else "FAIL"
        print(
            f"{mark}  {row['id']}  {row['outcome']}  {row['diagnosis']}  {row['seconds']} s",
            file=sys.stderr,
            flush=True,
        )

    report = evaluate_answers(
        agent.run,
        questions,
        args.repeats,
        ids=args.ids,
        on_row=show,
        search=app.retriever.search,
    )
    report["settings"] = {
        name: getattr(app.settings, name)
        for name in dict.fromkeys((*ANSWER_SETTINGS, *EVAL_SETTINGS))
    }
    report["prompt_hash"] = hashlib.sha256(agent.system_prompt.encode()).hexdigest()[:16]
    report["index_version"] = app.retriever.index_version

    if args.save:
        Path(args.save).write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    output = {name: value for name, value in report.items() if name != "results"}

    if before is not None:
        output = compare_answer_reports(before, report)

    print(json.dumps(output, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
