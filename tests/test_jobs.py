"""Module 7: ingest as a background job.

The HTTP request only records the job (202 + job ID). A worker runs jobs
one at a time; the client polls GET /api/v1/jobs/<id>.

Most tests use TestClient WITHOUT `with`, so the API's startup does not
run and no worker thread starts: the test runs the worker by hand
(worker.run_once()), so every step happens in a known order.
"""

from __future__ import annotations

import signal
import threading
import time
from dataclasses import replace

import pytest
from conftest import PEOPLE
from fakes import FakeJobQueue, make_limiter
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY
from redis import Redis
from sqlalchemy.exc import OperationalError

from rag_assistant import api
from rag_assistant import worker as worker_process
from rag_assistant.jobs import (
    DONE,
    FAILED,
    QUEUED,
    IngestWorker,
    Job,
    QueueStats,
    QueueStatsSampler,
    RedisJobQueue,
    run_worker_process,
)
from rag_assistant.jobs import worker as worker_module
from rag_shared.observability import mark_queue_unreadable
from rag_shared.observability.metrics import HTTP_REQUESTS


@pytest.fixture
def client(monkeypatch, app, documents):
    """API over an EMPTY index, with two documents waiting in the folder."""
    monkeypatch.setattr(api.dependencies, "get_application", lambda: app)
    return TestClient(api.app)


def submit(client: TestClient, path: str = ".", user: str = "alice") -> str:
    headers = {"Authorization": f"Bearer {user}"}
    response = client.post("/api/v1/ingest", json={"relative_path": path}, headers=headers)
    assert response.status_code == 202, response.text
    return response.json()["id"]


def status(client: TestClient, job_id: str, user: str = "alice") -> dict:
    headers = {"Authorization": f"Bearer {user}"}
    response = client.get(f"/api/v1/jobs/{job_id}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def metric(name: str, **labels: str) -> float:
    """A metric's current value. Metrics are global: compare before and after."""
    return REGISTRY.get_sample_value(name, labels) or 0.0


def crash_until_given_up(app, job_id: str) -> None:
    """The worker dies during this job max_attempts times: the next run gives up."""
    for _ in range(app.ingest_worker.max_attempts):
        app.job_queue.claim()
        app.job_queue.requeue_abandoned()


# ---------- the contract ----------


def test_ingest_answers_before_doing_the_work(client, app):
    response = client.post("/api/v1/ingest", json={})

    assert response.status_code == 202
    assert app.store.count() == 0  # nothing indexed yet: that is the worker's job

    job = response.json()
    assert job["status"] == QUEUED
    assert response.headers["Location"] == f"/api/v1/jobs/{job['id']}"
    assert "client" not in job


def test_the_worker_runs_the_job_and_the_status_shows_the_result(client, app):
    job_id = submit(client)
    assert status(client, job_id)["status"] == QUEUED

    app.ingest_worker.run_once()

    job = status(client, job_id)
    assert job["status"] == DONE
    assert job["attempts"] == 1
    assert job["result"]["files"] == 2
    assert job["result"]["indexed_chunks_total"] == app.store.count() > 0


def test_jobs_run_one_at_a_time_in_order(client, app):
    first = submit(client, "loan_policy.md")
    second = submit(client, "api_standard.md")

    assert app.ingest_worker.run_once().id == first
    assert status(client, second)["status"] == QUEUED
    assert app.ingest_worker.run_once().id == second
    assert app.ingest_worker.run_once() is None  # queue empty


def test_bad_requests_are_refused_at_once_and_never_queued(client, app):
    assert client.post("/api/v1/ingest", json={"relative_path": "../"}).status_code == 400
    assert client.post("/api/v1/ingest", json={"relative_path": "missing.md"}).status_code == 404
    assert app.ingest_worker.run_once() is None


# ---------- when jobs go wrong ----------


def test_a_failed_job_is_recorded_and_the_worker_keeps_going(monkeypatch, client, app):
    real_ingest = app.ingestion.ingest
    calls = []

    def ingest_crashing_once(target=None):
        calls.append(target)
        if len(calls) == 1:
            raise RuntimeError("disk error at C:/secret/path")
        return real_ingest(target)

    monkeypatch.setattr(app.ingestion, "ingest", ingest_crashing_once)
    first = submit(client)
    second = submit(client, "loan_policy.md")  # another path: the same one would join `first`

    app.ingest_worker.run_once()
    app.ingest_worker.run_once()

    failed = status(client, first)
    assert failed["status"] == FAILED
    assert first in failed["error"]  # the ID to find the details in the worker log...
    assert "secret" not in failed["error"]  # ...but not the internal details themselves
    assert status(client, second)["status"] == DONE


def test_a_job_whose_file_vanished_before_it_ran_fails_cleanly(client, app, documents):
    job_id = submit(client, "loan_policy.md")
    (documents / "loan_policy.md").unlink()

    app.ingest_worker.run_once()

    job = status(client, job_id)
    assert job["status"] == FAILED
    assert job["error"] == "Document path was not found"


def test_a_job_left_by_a_crashed_worker_runs_again(client, app):
    job_id = submit(client)
    app.job_queue.claim()  # a worker takes it... and dies before finish()

    assert app.job_queue.requeue_abandoned() == 1  # the next worker start
    assert status(client, job_id)["status"] == QUEUED

    app.ingest_worker.run_once()

    job = status(client, job_id)
    assert job["status"] == DONE
    assert job["attempts"] == 2  # at-least-once: it ran twice, which ingest allows


def test_a_job_that_keeps_killing_the_worker_is_given_up(monkeypatch, client, app):
    job_id = submit(client)
    crash_until_given_up(app, job_id)

    monkeypatch.setattr(
        app.ingestion, "ingest", lambda target=None: pytest.fail("a poison job must not run again")
    )
    app.ingest_worker.run_once()

    job = status(client, job_id)
    assert job["status"] == FAILED
    assert job["error"].startswith("Gave up after 3 attempts")


def test_queue_down_means_503_not_a_job_that_was_never_stored(client, app):
    down = Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.2)
    app.job_queue = RedisJobQueue(down)

    response = client.post("/api/v1/ingest", json={})

    assert response.status_code == 503
    assert int(response.headers["Retry-After"]) > 0
    assert client.get(f"/api/v1/jobs/{'0' * 32}").status_code == 503


# ---------- who can see a job ----------


def test_unknown_and_malformed_job_ids_are_404(client):
    assert client.get(f"/api/v1/jobs/{'0' * 32}").status_code == 404
    assert client.get("/api/v1/jobs/not-a-job-id").status_code == 404


def test_a_user_cannot_read_another_users_job(client):
    job_id = submit(client, user="alice")
    bob = {"Authorization": "Bearer bob"}

    assert client.get(f"/api/v1/jobs/{job_id}", headers=bob).status_code == 404
    assert status(client, job_id, user="alice")["status"] == QUEUED


def test_polling_a_job_does_not_use_up_the_rate_limit(client, app):
    app.rate_limiter = make_limiter(1)  # one ingest or chat per minute

    job_id = submit(client)

    for _ in range(5):
        status(client, job_id)
    assert client.post("/api/v1/ingest", json={}).status_code == 429


def test_job_polls_share_one_metrics_label(client):
    route = "/api/v1/jobs/{job_id}"
    before = HTTP_REQUESTS.labels(method="GET", route=route, status="404")._value.get()

    client.get(f"/api/v1/jobs/{'1' * 32}")
    client.get(f"/api/v1/jobs/{'2' * 32}")

    # One series for every job ID, not one per ID (which would grow forever).
    assert HTTP_REQUESTS.labels(method="GET", route=route, status="404")._value.get() == before + 2


# ---------- where the worker runs ----------


def test_the_api_runs_the_worker_in_a_thread_by_default(monkeypatch, app, documents):
    app.warm_up = lambda: None  # no models to load in tests
    monkeypatch.setattr(api.dependencies, "get_application", lambda: app)

    with TestClient(api.app) as client:  # `with`: startup runs, the worker thread starts
        job_id = submit(client)

        deadline = time.monotonic() + 10
        while status(client, job_id)["status"] != DONE and time.monotonic() < deadline:
            time.sleep(0.05)

        assert status(client, job_id)["status"] == DONE


def test_thread_mode_refuses_to_start_in_several_api_processes(monkeypatch, app):
    app.warm_up = lambda: None
    monkeypatch.setattr(api.dependencies, "get_application", lambda: app)
    monkeypatch.setenv("WEB_CONCURRENCY", "2")

    with pytest.raises(RuntimeError, match="only one writer"):
        with TestClient(api.app):
            pass


def test_a_stop_signal_lets_the_current_job_finish(monkeypatch, client, app):
    # `docker stop` sends SIGTERM. The job running at that moment must end
    # as "done", not be cut off halfway.
    real_ingest = app.ingestion.ingest
    job_started = threading.Event()

    def slow_ingest(target=None):
        job_started.set()
        time.sleep(0.5)
        return real_ingest(target)

    monkeypatch.setattr(app.ingestion, "ingest", slow_ingest)
    job_id = submit(client)

    # The signal arrives while the job runs (from another thread, like Docker).
    threading.Thread(
        target=lambda: job_started.wait(5) and signal.raise_signal(signal.SIGTERM)
    ).start()

    handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        run_worker_process(app.ingest_worker)  # returns once stopped
    finally:
        for sig, handler in handlers.items():
            signal.signal(sig, handler)

    assert status(client, job_id)["status"] == DONE


def test_an_external_worker_serves_its_own_metrics(monkeypatch, app):
    # In Docker the worker is its own process: the API's /metrics cannot show
    # its job counters, so it serves them itself (WORKER_METRICS_PORT).
    from rag_assistant.jobs import worker as worker_module

    served: list[int] = []
    monkeypatch.setattr(worker_module, "start_metrics_server", served.append)
    monkeypatch.setattr(app.ingest_worker, "run", lambda stop: None)
    handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        run_worker_process(app.ingest_worker, metrics_port=9101)
    finally:
        for sig, handler in handlers.items():
            signal.signal(sig, handler)

    assert served == [9101]


def test_the_worker_process_runs_the_apps_worker(monkeypatch, app):
    # docker-compose.yml starts it: python -m rag_assistant.worker
    started = []
    monkeypatch.setattr(worker_process.Settings, "from_env", lambda: app.settings)
    monkeypatch.setattr(worker_process, "Application", lambda settings: app)
    monkeypatch.setattr(worker_process, "setup_logging", lambda level: None)
    monkeypatch.setattr(worker_process, "run_worker_process", lambda *args: started.append(args))

    worker_process.main()

    assert started == [(app.ingest_worker, app.settings.worker_metrics_port)]


def test_the_worker_heartbeat_lasts_through_a_long_job(monkeypatch, app, documents):
    # The heartbeat comes from its own thread: a job that takes minutes must
    # not make the worker look dead, or IngestWorkerDown would fire.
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


def test_the_worker_survives_redis_going_down(app, monkeypatch):
    monkeypatch.setattr(worker_module, "ERROR_WAIT_SECONDS", 0.05)
    down = Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.1)
    worker = IngestWorker(RedisJobQueue(down), app.ingestion, app.index_sync, poll_seconds=0.05)
    stop = threading.Event()

    thread = threading.Thread(target=worker.run, args=(stop,))
    thread.start()
    time.sleep(0.5)  # several failed polls

    assert thread.is_alive()  # still trying, not crashed

    stop.set()
    thread.join(timeout=5)
    assert not thread.is_alive()


def test_a_dead_queue_does_not_flood_the_log(app, caplog):
    class DeadQueue(FakeJobQueue):
        def claim(self) -> Job | None:
            raise ConnectionError("Redis is down")

    worker = IngestWorker(DeadQueue(), app.ingestion, app.index_sync, poll_seconds=0.01)
    stop = threading.Event()
    thread = threading.Thread(target=worker.run, args=(stop,))
    thread.start()
    time.sleep(0.3)

    stop.set()
    thread.join(timeout=2)  # the long wait must not delay a shutdown

    assert not thread.is_alive()
    assert [record.message for record in caplog.records].count(
        "Ingest worker could not read the queue"
    ) == 1


# ---------- backpressure: the queue has a size limit ----------


def test_a_full_queue_answers_503_and_stores_nothing(client, app):
    app.settings = replace(app.settings, max_queued_jobs=2)
    submit(client, "loan_policy.md")
    submit(client, "api_standard.md")

    response = client.post("/api/v1/ingest", json={"relative_path": "."})

    assert response.status_code == 503  # the system is full: 503, not the per-client 429
    assert int(response.headers["Retry-After"]) > 0
    assert app.job_queue.queued_count() == 2  # the refused job was never stored


def test_space_frees_up_when_the_worker_takes_a_job(client, app):
    app.settings = replace(app.settings, max_queued_jobs=1)
    submit(client, "loan_policy.md")
    app.ingest_worker.run_once()

    submit(client, "api_standard.md")  # 202 again: the queue has room


# ---------- deduplication: the same request joins the queued job ----------


def test_the_same_request_while_queued_returns_the_same_job(client, app):
    first = submit(client)
    second = submit(client)  # double click, or a client retry

    assert second == first
    assert app.job_queue.queued_count() == 1
    app.ingest_worker.run_once()
    assert app.ingest_worker.run_once() is None  # it ran once


def test_a_request_after_the_job_started_gets_its_own_job(client, app):
    # The running job may have read the files before this request's change,
    # so the request must not be merged into it.
    first = submit(client)
    app.job_queue.claim()  # the worker started it

    assert submit(client) != first


def test_requests_for_other_paths_or_other_users_are_not_merged(client):
    alice_all = submit(client, ".", user="alice")

    assert submit(client, "loan_policy.md", user="alice") != alice_all
    # Bob gets his own job: merged into Alice's, he could not even read it (404).
    assert submit(client, ".", user="bob") != alice_all


def test_a_duplicate_still_gets_its_job_when_the_queue_is_full(client, app):
    app.settings = replace(app.settings, max_queued_jobs=1)
    first = submit(client)

    assert submit(client) == first  # joining a job takes no new place in the queue


# ---------- graceful shutdown in thread mode ----------


def test_stopping_the_api_lets_the_running_job_finish(monkeypatch, app, documents):
    # A deploy stops the API (SIGTERM). In thread mode the API runs the worker,
    # so it must wait for the current job instead of cutting it off.
    app.warm_up = lambda: None
    monkeypatch.setattr(api.dependencies, "get_application", lambda: app)
    job_started = threading.Event()
    real_ingest = app.ingestion.ingest

    def slow_ingest(target=None):
        job_started.set()
        time.sleep(6)  # longer than the API used to wait (5 s)
        return real_ingest(target)

    monkeypatch.setattr(app.ingestion, "ingest", slow_ingest)

    with TestClient(api.app) as client:
        job_id = submit(client)
        assert job_started.wait(5)
    # Leaving the `with` ran the API's shutdown.

    job = app.job_queue.get(job_id)
    assert job is not None and job.status == DONE



# ---------- observability: metrics and the dead-letter list ----------


def test_a_finished_job_is_counted_with_its_wait_and_duration(client, app):
    done = metric("rag_jobs_finished_total", outcome="done")
    runs = metric("rag_job_duration_seconds_count")
    waits = metric("rag_job_wait_seconds_count")

    submit(client)
    app.ingest_worker.run_once()

    assert metric("rag_jobs_finished_total", outcome="done") == done + 1
    assert metric("rag_job_duration_seconds_count") == runs + 1
    assert metric("rag_job_wait_seconds_count") == waits + 1


def test_a_job_run_again_after_a_crash_is_a_retry_not_a_second_wait(client, app):
    submit(client)
    app.job_queue.claim()  # the worker dies during this job...
    app.job_queue.requeue_abandoned()  # ...and restarts
    retries = metric("rag_jobs_retried_total")
    waits = metric("rag_job_wait_seconds_count")

    app.ingest_worker.run_once()

    assert metric("rag_jobs_retried_total") == retries + 1
    # Its created_at is from before the first run: that "wait" would include it.
    assert metric("rag_job_wait_seconds_count") == waits


def test_a_job_that_raised_goes_to_the_dead_letter_list(monkeypatch, client, app):
    def broken_ingest(target=None):
        raise RuntimeError("corrupt PDF")

    monkeypatch.setattr(app.ingestion, "ingest", broken_ingest)
    errors = metric("rag_jobs_finished_total", outcome="error")
    job_id = submit(client)

    app.ingest_worker.run_once()

    assert [job.id for job in app.job_queue.dead_letters()] == [job_id]
    assert app.job_queue.stats().dead_letter == 1
    assert metric("rag_jobs_finished_total", outcome="error") == errors + 1


def test_a_given_up_job_goes_to_the_dead_letter_list_without_a_duration(client, app):
    job_id = submit(client)
    crash_until_given_up(app, job_id)
    gave_up = metric("rag_jobs_finished_total", outcome="gave_up")
    runs = metric("rag_job_duration_seconds_count")

    app.ingest_worker.run_once()

    assert [job.id for job in app.job_queue.dead_letters()] == [job_id]
    assert metric("rag_jobs_finished_total", outcome="gave_up") == gave_up + 1
    assert metric("rag_job_duration_seconds_count") == runs  # it never ran


def test_a_job_whose_file_vanished_stays_off_the_dead_letter_list(client, app, documents):
    not_found = metric("rag_jobs_finished_total", outcome="not_found")
    submit(client, "loan_policy.md")
    (documents / "loan_policy.md").unlink()

    app.ingest_worker.run_once()

    # The client already got the error, and retrying cannot bring the file back.
    assert app.job_queue.dead_letters() == []
    assert metric("rag_jobs_finished_total", outcome="not_found") == not_found + 1


def fail_one(monkeypatch, client, app, path: str = "loan_policy.md", user: str = "alice") -> str:
    """Submit a job that raises. Ingest works again afterwards: the file is fixed."""
    with monkeypatch.context() as broken:
        broken.setattr(app.ingestion, "ingest", lambda target=None: 1 / 0)
        job_id = submit(client, path, user)
        app.ingest_worker.run_once()
    return job_id


def retry(client: TestClient, job_id: str, user: str = "alice"):
    headers = {"Authorization": f"Bearer {user}"}
    return client.post(f"/api/v1/failed-jobs/{job_id}/retry", headers=headers)


def failed_ids(client: TestClient) -> list[str]:
    return [job["id"] for job in client.get("/api/v1/failed-jobs").json()["jobs"]]


def test_admins_see_every_failed_job_newest_first(monkeypatch, client, app):
    assert failed_ids(client) == []
    first = fail_one(monkeypatch, client, app, "loan_policy.md", user="alice")
    second = fail_one(monkeypatch, client, app, "api_standard.md", user="bob")

    jobs = client.get("/api/v1/failed-jobs").json()["jobs"]

    assert [job["id"] for job in jobs] == [second, first]
    assert jobs[1]["relative_path"] == "loan_policy.md"
    assert jobs[1]["status"] == FAILED
    assert first in jobs[1]["error"]  # to find the details in the worker log
    assert "client" not in jobs[1]


def test_retrying_a_failed_job_queues_a_new_one_and_keeps_the_old_one(monkeypatch, client, app):
    old_id = fail_one(monkeypatch, client, app)

    response = retry(client, old_id)

    new = response.json()
    assert response.status_code == 202
    assert response.headers["Location"] == f"/api/v1/jobs/{new['id']}"
    assert new["id"] != old_id
    assert new["relative_path"] == "loan_policy.md" and new["status"] == QUEUED
    assert failed_ids(client) == []
    assert status(client, old_id)["status"] == FAILED  # kept as history

    app.ingest_worker.run_once()
    assert status(client, new["id"])["status"] == DONE


def test_a_retried_job_belongs_to_the_admin_who_retried_it(monkeypatch, client, app):
    old_id = fail_one(monkeypatch, client, app, user="alice")

    new_id = retry(client, old_id, user="bob").json()["id"]

    # Alice's job would answer 404 to Bob: he could not follow his own retry.
    assert status(client, new_id, user="bob")["status"] == QUEUED


def test_only_a_job_on_the_list_can_be_retried(monkeypatch, client, app):
    retried = fail_one(monkeypatch, client, app)
    retry(client, retried)
    waiting = app.job_queue.queued_count()
    never_failed = submit(client, "api_standard.md")

    for job_id in (retried, never_failed, "0" * 32, "not-a-job-id"):
        response = retry(client, job_id)
        assert response.status_code == 404
        assert response.json()["code"] == "job_not_found"

    assert app.job_queue.queued_count() == waiting + 1  # only never_failed joined


def test_each_ingest_leaves_one_audit_row(monkeypatch, client, app):
    failed = fail_one(monkeypatch, client, app, user="alice")
    submit(client, "api_standard.md", "alice")
    submit(client, "api_standard.md", "alice")  # joins the waiting job
    retry(client, failed, user="bob")
    retry(client, failed, user="bob")  # no longer on the list

    alice, bob = PEOPLE["alice"].user_id, PEOPLE["bob"].user_id
    assert [(actor.user_id, actor.ip, path) for actor, path in app.ingest_audit.rows] == [
        (alice, "testclient", "loan_policy.md"),
        (alice, "testclient", "api_standard.md"),
        (bob, "testclient", "loan_policy.md"),
    ]


def test_without_an_audit_row_nothing_is_queued(monkeypatch, client, app):
    failed = fail_one(monkeypatch, client, app)

    def down(actor, relative_path):
        raise OperationalError("INSERT", {}, Exception("connection refused"))

    monkeypatch.setattr(app.ingest_audit, "record", down)

    for response in (client.post("/api/v1/ingest", json={}), retry(client, failed)):
        assert response.status_code == 503
        assert response.json()["code"] == "database_unavailable"

    assert app.job_queue.queued_count() == 0
    assert failed_ids(client) == [failed]


def test_a_retry_refused_by_a_full_queue_stays_on_the_list(monkeypatch, client, app):
    job_id = fail_one(monkeypatch, client, app)
    app.settings = replace(app.settings, max_queued_jobs=1)
    submit(client, "api_standard.md")

    response = retry(client, job_id)

    assert response.status_code == 503
    assert response.json()["code"] == "queue_full"
    assert response.headers["Retry-After"] == "30"
    assert failed_ids(client) == [job_id]
    assert len(app.ingest_audit.rows) == 2  # the two jobs that were queued


class FlakyQueue(FakeJobQueue):
    """A queue whose first `failures` reads fail, like Redis going down."""

    def __init__(self, failures: int) -> None:
        super().__init__()
        self.failures = failures

    def stats(self) -> QueueStats:
        if self.failures:
            self.failures -= 1
            raise ConnectionError("Redis is down")
        return super().stats()


def test_the_sampler_says_when_the_queue_cannot_be_read():
    queue = FlakyQueue(failures=1)
    queue.submit(Job.new("c", "a.md"))
    sampler = QueueStatsSampler(queue)

    sampler.sample()
    # Without it, the last values would stay and look like a healthy queue.
    assert metric("rag_jobs_queue_up") == 0

    sampler.sample()  # Redis is back
    assert metric("rag_jobs_queue_up") == 1
    assert metric("rag_jobs_queued") == 1


def test_the_sampler_thread_keeps_going_while_the_queue_is_down():
    stop = threading.Event()
    thread = QueueStatsSampler(FlakyQueue(failures=1000), every_seconds=0.01).start(stop)
    time.sleep(0.1)  # several failed reads

    assert thread.is_alive()
    assert metric("rag_jobs_queue_up") == 0

    stop.set()
    thread.join(timeout=2)
    assert not thread.is_alive()


def test_the_api_serves_queue_metrics_without_reading_redis(monkeypatch, app):
    # /metrics only reads gauges; the sampler thread started by the API sets them.
    app.warm_up = lambda: None
    monkeypatch.setattr(api.dependencies, "get_application", lambda: app)
    app.ingest_worker.run = lambda stop: None  # no worker: the jobs keep waiting
    app.job_queue.submit(Job.new("c", "a.md"))
    app.job_queue.submit(Job.new("c", "b.md"))
    mark_queue_unreadable()  # metrics are global: only the API's sampler can set 1 now

    with TestClient(api.app) as client:
        deadline = time.monotonic() + 5
        while metric("rag_jobs_queue_up") != 1 and time.monotonic() < deadline:
            time.sleep(0.02)

        body = client.get("/metrics").text

    assert "rag_jobs_queued 2.0" in body
    assert "rag_jobs_queue_up 1.0" in body
    assert "rag_jobs_workers_active 0.0" in body
