"""`local-rag jobs`: the ingest queue as an operator sees it.

stats  - waiting and running jobs, oldest wait, worker heartbeat, failed count
failed - the dead-letter list: failed jobs a human should look at
retry  - queue a new job for a failed job's path
"""

from __future__ import annotations

import json
import sys

import pytest
from redis import Redis

from rag_assistant import cli
from rag_assistant.jobs import FAILED, QUEUED, Job, RedisJobQueue


def run_jobs(monkeypatch, app, *args: str) -> None:
    monkeypatch.setattr(cli, "Application", lambda: app)
    monkeypatch.setattr(sys, "argv", ["local-rag", "jobs", *args])
    cli.main()


@pytest.fixture
def shared_app(app):
    """As if REDIS_URL were set: the queue is shared with the API and worker.
    (It stays the in-memory one: the commands only talk to the queue.)"""
    app.redis = object()
    return app


def fail_a_job(app, path: str = "a.md") -> Job:
    job = Job.new("alice", path)
    app.job_queue.submit(job)
    claimed = app.job_queue.claim()
    claimed.fail(f"Ingest failed (job_id={job.id})")
    app.job_queue.finish(claimed, dead_letter=True)
    return claimed


def test_stats_prints_the_queue_state(monkeypatch, capsys, shared_app):
    shared_app.job_queue.submit(Job.new("alice", "a.md"))
    fail_a_job(shared_app, "b.md")

    run_jobs(monkeypatch, shared_app, "stats")

    stats = json.loads(capsys.readouterr().out)
    assert stats["queued"] == 1
    assert stats["running"] == 0
    assert stats["dead_letter"] == 1
    assert stats["worker_alive"] is False


def test_failed_lists_what_a_human_needs_to_look_at(monkeypatch, capsys, shared_app):
    job = fail_a_job(shared_app)

    run_jobs(monkeypatch, shared_app, "failed")

    [listed] = json.loads(capsys.readouterr().out)
    assert listed["id"] == job.id
    assert listed["path"] == "a.md"
    assert listed["attempts"] == 1
    assert job.id in listed["error"]
    assert listed["failed_at"].endswith("+00:00")


def test_retry_queues_a_new_job_for_the_same_path(monkeypatch, capsys, shared_app):
    old = fail_a_job(shared_app)

    run_jobs(monkeypatch, shared_app, "retry", old.id)

    assert "Queued job" in capsys.readouterr().out
    new = shared_app.job_queue.claim()
    assert new is not None and new.id != old.id and new.relative_path == "a.md"
    assert new.client == "alice"  # still the client's job: they can read it
    assert shared_app.job_queue.get(old.id).status == FAILED  # kept as history
    assert shared_app.job_queue.dead_letters() == []


def test_retry_refuses_a_job_that_is_not_on_the_failed_list(monkeypatch, shared_app):
    job = Job.new("alice", "a.md")
    shared_app.job_queue.submit(job)

    with pytest.raises(SystemExit, match="Not on the failed list"):
        run_jobs(monkeypatch, shared_app, "retry", job.id)

    assert shared_app.job_queue.get(job.id).status == QUEUED


def test_jobs_needs_redis(monkeypatch, app):
    # Without Redis the queue lives in the API's memory: this process would
    # only see its own empty queue and report "all fine".
    with pytest.raises(SystemExit, match="REDIS_URL"):
        run_jobs(monkeypatch, app, "stats")


def test_jobs_says_when_redis_is_unreachable(monkeypatch, shared_app):
    down = Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.2)
    shared_app.job_queue = RedisJobQueue(down)

    with pytest.raises(SystemExit, match="unreachable"):
        run_jobs(monkeypatch, shared_app, "failed")
