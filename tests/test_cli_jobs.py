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


def fail_a_job(app, path: str = "a.md") -> Job:
    job = Job.new("alice", path)
    app.job_queue.submit(job)
    claimed = app.job_queue.claim()
    claimed.fail(f"Ingest failed (job_id={job.id})")
    app.job_queue.finish(claimed, dead_letter=True)
    return claimed


def test_stats_prints_the_queue_state(monkeypatch, capsys, app):
    app.job_queue.submit(Job.new("alice", "a.md"))
    fail_a_job(app, "b.md")

    run_jobs(monkeypatch, app, "stats")

    stats = json.loads(capsys.readouterr().out)
    assert stats["queued"] == 1
    assert stats["running"] == 0
    assert stats["dead_letter"] == 1
    assert stats["worker_alive"] is False


def test_failed_lists_what_a_human_needs_to_look_at(monkeypatch, capsys, app):
    job = fail_a_job(app)

    run_jobs(monkeypatch, app, "failed")

    [listed] = json.loads(capsys.readouterr().out)
    assert listed["id"] == job.id
    assert listed["path"] == "a.md"
    assert listed["attempts"] == 1
    assert job.id in listed["error"]
    assert listed["failed_at"].endswith("+00:00")


def test_retry_queues_a_new_job_for_the_same_path(monkeypatch, capsys, app):
    old = fail_a_job(app)

    run_jobs(monkeypatch, app, "retry", old.id)

    assert "Queued job" in capsys.readouterr().out
    new = app.job_queue.claim()
    assert new is not None and new.id != old.id and new.relative_path == "a.md"
    assert new.client == "alice"  # still the client's job: they can read it
    assert app.job_queue.get(old.id).status == FAILED  # kept as history
    assert app.job_queue.dead_letters() == []


def test_retry_refuses_a_job_that_is_not_on_the_failed_list(monkeypatch, app):
    job = Job.new("alice", "a.md")
    app.job_queue.submit(job)

    with pytest.raises(SystemExit, match="Not on the failed list"):
        run_jobs(monkeypatch, app, "retry", job.id)

    assert app.job_queue.get(job.id).status == QUEUED


def test_jobs_says_when_redis_is_unreachable(monkeypatch, app):
    down = Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.2)
    app.job_queue = RedisJobQueue(down)

    with pytest.raises(SystemExit, match="unreachable"):
        run_jobs(monkeypatch, app, "failed")
