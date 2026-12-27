from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from redis.exceptions import RedisError
from sqlalchemy.exc import DBAPIError

from .application import Application
from .auth.service import delete_ended_sessions
from .config import Settings
from .db import create_db_engine
from .evaluation import compare_reports, evaluate_retrieval
from .jobs import DONE, FAILED, Job, run_worker_process
from .observability import (
    clean_request_id,
    end_request,
    get_timings,
    setup_logging,
    start_request,
)

logger = logging.getLogger(__name__)

# How often `local-rag ingest` asks about a job it handed to the worker.
JOB_POLL_SECONDS = 0.5


def build_parser() -> argparse.ArgumentParser:

    parser = argparse.ArgumentParser(
        description="Local-first Agentic RAG"
    )

    subparsers = parser.add_subparsers(
        dest="command",
        required=True
    )

    # Worker command: runs ingest jobs submitted through the API.
    subparsers.add_parser(
        "worker",
        help="Run ingest jobs from the queue until stopped (needs REDIS_URL)"
    )

    # Jobs commands: look at the ingest queue in Redis.
    jobs_parser = subparsers.add_parser(
        "jobs",
        help="Look at the ingest queue: stats, failed jobs, retry (needs REDIS_URL)"
    )

    jobs_commands = jobs_parser.add_subparsers(
        dest="jobs_command",
        required=True
    )

    jobs_commands.add_parser(
        "stats",
        help="Waiting and running jobs, oldest wait, worker heartbeat, failed jobs"
    )

    failed_parser = jobs_commands.add_parser(
        "failed",
        help="Failed jobs a human should look at (last 7 days), newest first"
    )

    failed_parser.add_argument(
        "--limit",
        type=int,
        default=20
    )

    retry_parser = jobs_commands.add_parser(
        "retry",
        help="Queue a new job for a failed job's path; the old one stays as history"
    )

    retry_parser.add_argument(
        "job_id",
        help="ID from `local-rag jobs failed`"
    )

    # Auth commands: only the accounts database, no models or Redis.
    auth_parser = subparsers.add_parser(
        "auth",
        help="Look after the logins in PostgreSQL (needs DATABASE_URL)"
    )

    auth_commands = auth_parser.add_subparsers(
        dest="auth_command",
        required=True
    )

    auth_commands.add_parser(
        "cleanup",
        help="Delete logins that ended more than a day ago, with their refresh tokens"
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

    eval_parser.add_argument(
        "--save",
        metavar="FILE",
        help="Also write the report, with the settings that produced it, to a JSON file"
    )

    eval_parser.add_argument(
        "--compare",
        metavar="FILE",
        help="Print only what changed since a saved report"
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

    if args.command == "auth":
        # Before Application(): the admin server has no Chroma and no Redis.
        _clean_up_logins()
        return

    app = Application()

    if args.command == "worker":

        _run_worker(app)

    elif args.command == "jobs":

        _jobs(app, args)

    elif args.command == "ingest":

        print(json.dumps(_ingest(app, args.path), indent=2))

    elif args.command == "ask":

        # Collect per-step timings, as the API does for every request.
        tokens = start_request(clean_request_id(None))
        started = time.perf_counter()

        try:

            result = app.agent.run(
                args.question,
                args.session_id
            )

            timings = get_timings()

        finally:

            end_request(tokens)

        total_ms = (time.perf_counter() - started) * 1000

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

        # In the order the steps ran. The first question after the CLI starts
        # also pays for loading the models (shown under embed and rerank).
        print("\nTimings:")

        for step, elapsed_ms in timings.items():

            print(f"- {step}: {elapsed_ms:.1f} ms")

        print(f"- total: {total_ms:.1f} ms")

    elif args.command == "eval":

        _evaluate(app, args)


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


def _evaluate(app: Application, args: argparse.Namespace) -> None:
    """`local-rag eval`: score retrieval; optionally save it, or compare with a saved run."""

    report = evaluate_retrieval(
        app.retriever,
        Path(args.file).resolve(),
        top_k=args.top_k,
    )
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
            json.dumps(report, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    print(json.dumps(output, indent=2, ensure_ascii=False))


def _run_worker(app: Application) -> None:

    if app.redis is None:
        raise SystemExit(
            "The worker needs REDIS_URL: it takes jobs from the queue the API writes to."
        )

    setup_logging(app.settings.log_level)
    run_worker_process(app.ingest_worker, app.settings.worker_metrics_port)


def _clean_up_logins() -> None:
    """`local-rag auth cleanup`: only saves space. An expired login is refused anyway."""

    engine = create_db_engine(Settings.from_env().database_url)

    if engine is None:
        raise SystemExit("`local-rag auth` works on the accounts database: set DATABASE_URL.")

    try:
        deleted = delete_ended_sessions(engine)
    except DBAPIError as exc:
        raise SystemExit(
            f"PostgreSQL: {exc.orig}\n"
            "If this is about permissions: rag_admin may delete logins, rag_chat may not."
        ) from None

    print(f"Deleted {deleted} ended logins.")


def _jobs(app: Application, args: argparse.Namespace) -> None:
    """`local-rag jobs stats | failed | retry <id>`: the queue as an operator sees it."""

    if app.redis is None:
        # Without Redis the queue lives in the API process's memory: this
        # process would only see its own, empty one.
        raise SystemExit("`local-rag jobs` reads the queue in Redis: set REDIS_URL.")

    queue = app.job_queue

    try:
        if args.jobs_command == "stats":
            print(json.dumps(asdict(queue.stats()), indent=2))

        elif args.jobs_command == "failed":
            print(json.dumps([_failed_job(job) for job in queue.dead_letters(args.limit)], indent=2))

        elif args.jobs_command == "retry":
            job = queue.retry_dead_letter(args.job_id)

            if job is None:
                raise SystemExit(f"Not on the failed list: {args.job_id} (see `local-rag jobs failed`)")

            print(f"Queued job {job.id} for {job.relative_path} (replaces {args.job_id}).")

    except RedisError as exc:
        raise SystemExit(f"Redis (REDIS_URL) is unreachable: {exc}") from None


def _failed_job(job: Job) -> dict[str, Any]:
    finished = datetime.fromtimestamp(job.finished_at or 0, tz=timezone.utc)

    return {
        "id": job.id,
        "failed_at": finished.isoformat(timespec="seconds"),
        "attempts": job.attempts,
        "path": job.relative_path,
        "client": job.client,
        "error": job.error,
    }


def _ingest(app: Application, path: str) -> dict[str, Any]:
    """Index documents without becoming a second index writer.

    Embedded Chroma supports one writing process: the ingest worker. If one
    is running (its heartbeat is in the queue), hand it a job and wait. If
    none is, nothing else is writing, so index here.
    """

    root = app.settings.documents_path.resolve()
    root.mkdir(parents=True, exist_ok=True)
    target = (root / path).resolve()

    if target != root and root not in target.parents:
        raise SystemExit(f"--path must be inside the documents folder: {root}")

    if not target.exists():
        raise SystemExit(f"Not found: {target}")

    try:
        worker_running = app.job_queue.worker_alive()
    except RedisError as exc:
        # Like the queue, fail CLOSED: maybe a worker is writing right now.
        raise SystemExit(
            "Redis (REDIS_URL) is unreachable, so it is unknown whether the ingest "
            "worker is writing to the index right now. Start Redis and try again, "
            f"or run without REDIS_URL to index without it. ({exc})"
        ) from None

    if worker_running:
        return _ingest_through_worker(app, target.relative_to(root).as_posix())

    logger.info("No ingest worker is running: indexing in this process")
    return {**app.ingestion.ingest(target), "indexed_chunks_total": app.store.count()}


def _ingest_through_worker(app: Application, relative_path: str) -> dict[str, Any]:

    job = Job.new("cli", relative_path)

    try:
        app.job_queue.submit(job)
        print(
            f"An ingest worker is running: queued job {job.id} for it. Waiting...",
            file=sys.stderr,
        )

        while True:
            time.sleep(JOB_POLL_SECONDS)
            current = app.job_queue.get(job.id)

            if current is None:
                raise SystemExit(f"Ingest job {job.id} disappeared from the queue.")

            if current.status == DONE:
                return current.result or {}

            if current.status == FAILED:
                raise SystemExit(f"Ingest job {job.id} failed: {current.error}")

            if not app.job_queue.worker_alive():
                raise SystemExit(
                    f"The ingest worker stopped before finishing job {job.id}. "
                    "It stays queued and runs when a worker starts again."
                )

    except KeyboardInterrupt:
        raise SystemExit(
            f"Stopped waiting. Job {job.id} keeps going in the worker: "
            f"GET /api/jobs/{job.id} shows its status."
        ) from None

    except RedisError as exc:
        raise SystemExit(f"Lost Redis while waiting for job {job.id}: {exc}") from None


if __name__ == "__main__":
    main()