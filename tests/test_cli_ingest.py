"""`local-rag ingest` must not become a second index writer.

Embedded Chroma supports one writing process, and the ingest worker is that
writer. So when a worker is running (its heartbeat is in the queue), the CLI
hands the job to it and waits, instead of writing to Chroma itself. With no
worker running nothing else is writing, so the CLI indexes in this process,
as before (the README's quick start runs `local-rag ingest` before any API).
"""

from __future__ import annotations

import json
import sys
import threading
import time

import pytest
from redis import Redis

from rag_assistant import cli
from rag_assistant.jobs import IngestWorker, Job, RedisJobQueue


def run_cli(monkeypatch, app, *args: str) -> None:
    monkeypatch.setattr(cli, "Application", lambda: app)
    monkeypatch.setattr(sys, "argv", ["local-rag", "ingest", *args])
    cli.main()


def record_who_ingests(monkeypatch, app) -> list[str]:
    """Names of the threads that called ingest(): who actually wrote the index."""
    threads: list[str] = []
    real_ingest = app.ingestion.ingest

    def recording_ingest(target=None):
        threads.append(threading.current_thread().name)
        return real_ingest(target)

    monkeypatch.setattr(app.ingestion, "ingest", recording_ingest)
    return threads


@pytest.fixture
def fast_polling(monkeypatch):
    monkeypatch.setattr(cli, "JOB_POLL_SECONDS", 0.02)


@pytest.fixture
def running_worker(app, fast_polling):
    """The app's ingest worker running in a thread, as in the API's thread mode."""
    app.ingest_worker.heartbeat_seconds = 0.05
    stop = threading.Event()
    thread = threading.Thread(target=app.ingest_worker.run, args=(stop,), name="ingest-worker")
    thread.start()

    deadline = time.monotonic() + 5
    while not app.job_queue.worker_alive():
        assert time.monotonic() < deadline, "the worker never showed a heartbeat"
        time.sleep(0.01)

    yield

    stop.set()
    thread.join(timeout=5)


def test_with_no_worker_the_cli_indexes_in_this_process(monkeypatch, capsys, app, documents):
    who = record_who_ingests(monkeypatch, app)

    run_cli(monkeypatch, app)

    printed = json.loads(capsys.readouterr().out)
    assert who == ["MainThread"]
    assert printed["files"] == 2
    assert printed["indexed_chunks_total"] == app.store.count() > 0
    assert app.job_queue.claim() is None  # nothing was queued


def test_with_a_worker_running_the_cli_hands_the_job_over(
    monkeypatch, capsys, app, documents, running_worker
):
    who = record_who_ingests(monkeypatch, app)

    run_cli(monkeypatch, app)

    output = capsys.readouterr()
    printed = json.loads(output.out)
    assert who == ["ingest-worker"]  # the worker wrote the index, not the CLI
    assert printed["files"] == 2
    assert printed["indexed_chunks_total"] == app.store.count() > 0
    assert "queued job" in output.err


def test_a_failed_job_makes_the_cli_fail(monkeypatch, app, documents, running_worker):
    def broken_ingest(target=None):
        raise RuntimeError("PDF parser crashed")

    monkeypatch.setattr(app.ingestion, "ingest", broken_ingest)

    with pytest.raises(SystemExit) as stopped:
        run_cli(monkeypatch, app)

    assert "failed" in str(stopped.value.code)
    assert "job_id=" in str(stopped.value.code)  # to find the details in the worker log


def test_the_cli_stops_waiting_when_the_worker_stops(monkeypatch, app, documents, fast_polling):
    # A heartbeat that is never renewed: a worker that was alive, then died
    # before taking the job.
    app.job_queue.worker_heartbeat(0.2)

    with pytest.raises(SystemExit) as stopped:
        run_cli(monkeypatch, app)

    assert "stays queued" in str(stopped.value.code)
    left_behind = app.job_queue.claim()
    assert left_behind is not None and left_behind.client == "cli"  # runs when a worker starts


def test_with_redis_down_the_cli_refuses_instead_of_guessing(monkeypatch, app, documents):
    # It cannot tell whether a worker is writing right now, so it must not write.
    down = Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.1)
    app.job_queue = RedisJobQueue(down)
    who = record_who_ingests(monkeypatch, app)

    with pytest.raises(SystemExit) as stopped:
        run_cli(monkeypatch, app)

    assert "Redis" in str(stopped.value.code)
    assert who == []
    assert app.store.count() == 0


def test_a_path_outside_the_documents_folder_is_refused_and_never_queued(
    monkeypatch, app, documents
):
    app.job_queue.worker_heartbeat(5)  # a worker is "running"

    with pytest.raises(SystemExit) as stopped:
        run_cli(monkeypatch, app, "--path", "../outside")

    assert "inside the documents folder" in str(stopped.value.code)
    assert app.job_queue.claim() is None


def test_the_worker_heartbeat_lasts_through_a_long_job(monkeypatch, app, documents):
    # The heartbeat comes from its own thread: a job that takes minutes must
    # not make the worker look dead, or the CLI would start writing too.
    worker = IngestWorker(
        app.job_queue, app.ingestion, app.index_sync, poll_seconds=0.02, heartbeat_seconds=0.05
    )
    job_started = threading.Event()
    real_ingest = app.ingestion.ingest

    def slow_ingest(target=None):
        job_started.set()
        time.sleep(0.6)
        return real_ingest(target)

    monkeypatch.setattr(app.ingestion, "ingest", slow_ingest)
    app.job_queue.submit(Job.new("test", "."))

    stop = threading.Event()
    thread = threading.Thread(target=worker.run, args=(stop,))
    thread.start()
    assert job_started.wait(5)

    time.sleep(0.4)  # longer than the heartbeat's lifetime (3 x 0.05 s)
    assert app.job_queue.worker_alive()

    stop.set()
    thread.join(timeout=5)
    assert not app.job_queue.worker_alive()  # cleared at once on a clean stop
