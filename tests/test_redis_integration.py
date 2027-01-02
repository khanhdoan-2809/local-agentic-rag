"""Integration tests: the Redis code paths against a REAL Redis.

The unit tests use the in-memory backends. These check what only a real Redis
can show: bytes round-trips, TTLs, MGET order, and state SHARED between two
instances (two API workers, or the API before and after a restart).

Where Redis comes from:
- REDIS_TEST_URL set: Redis must be reachable, else the tests FAIL.
- Not set: try redis://127.0.0.1:6379/15 (docker compose up redis),
  and skip if nothing answers.

Database 15 and a unique key prefix per test: they never touch the app's data
in database 0, and delete only the keys they wrote.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest
from fakes import FakeEmbedder
from prometheus_client import REGISTRY
from redis import Redis
from redis.client import Pipeline
from redis.exceptions import RedisError

from rag_assistant.agent import RedisSessionMemory, redis_memory
from rag_assistant.cache import (
    CachedEmbedder,
    RedisCache,
    create_redis_client,
    dump_answer,
    dump_principal,
    dump_vector,
    load_answer,
    load_principal,
    load_vector,
)
from rag_assistant.jobs import JOB_TTL_SECONDS, QUEUED, RUNNING, Job, QueueStats, RedisJobQueue
from rag_assistant.models import CitedSource, RetrievedChunk, Turn
from rag_assistant.retrieval import IndexVersionSync
from rag_assistant.security import RateLimiter
from rag_assistant.security.rate_limit import KEY_PREFIX
from rag_shared.auth.permissions import Principal, Role

pytestmark = pytest.mark.integration

LOCAL_DEFAULT_URL = "redis://127.0.0.1:6379/15"


def redis_url() -> str:
    return os.getenv("REDIS_TEST_URL") or LOCAL_DEFAULT_URL


@pytest.fixture(scope="module")
def redis_client() -> Redis:
    url = os.getenv("REDIS_TEST_URL")
    client = Redis.from_url(redis_url(), socket_connect_timeout=1)

    try:
        client.ping()
    except RedisError as exc:
        if url:
            pytest.fail(f"REDIS_TEST_URL is set but Redis is unreachable: {exc}")
        pytest.skip("No local Redis (start it with: docker compose up -d redis)")

    return client


@pytest.fixture
def prefix(redis_client: Redis) -> Iterator[str]:
    """A key prefix unique to this test; its keys are deleted afterwards."""
    unique = f"test:{uuid.uuid4().hex}"
    yield unique

    keys = list(redis_client.scan_iter(match=f"*{unique}*"))
    if keys:
        redis_client.delete(*keys)


class CountingEmbedder(FakeEmbedder):
    """FakeEmbedder that remembers how many texts it was asked to embed."""

    def __init__(self) -> None:
        super().__init__()
        self.embedded: list[str] = []

    def embed(self, texts: list[str]) -> np.ndarray:
        self.embedded.extend(texts)
        return super().embed(texts)


CHUNK = RetrievedChunk(
    chunk_id="0123456789abcdef01234567",
    text="Tối đa 80% giá trị tài sản.",  # non-ASCII must survive the round trip
    source="loan.pdf",
    page=3,
    score=0.91,
    title="Loan",
)


# ---------- RedisCache ----------


def test_answer_round_trips_through_redis(redis_client, prefix):
    cache = RedisCache(redis_client, prefix, dumps=dump_answer, loads=load_answer)
    value = ("Tối đa 80% [[0123456789abcdef01234567]]", (CHUNK,))

    cache.set("q1", value)

    assert cache.get("q1") == value


def test_vector_round_trips_as_raw_float32_bytes(redis_client, prefix):
    cache = RedisCache(redis_client, prefix, dumps=dump_vector, loads=load_vector)
    vector = np.array([0.25, -1.5, 3.0], dtype=np.float32)

    cache.set("v1", vector)

    assert redis_client.strlen(f"{prefix}:v1") == 3 * 4  # 3 float32 = 12 bytes
    np.testing.assert_array_equal(cache.get("v1"), vector)


def test_get_many_keeps_order_and_marks_misses(redis_client, prefix):
    cache = RedisCache(redis_client, prefix)
    cache.set_many({"a": "1", "c": "3"})

    assert cache.get_many(["a", "b", "c"]) == [b"1", None, b"3"]
    assert cache.stats()["hits"] == 2
    assert cache.stats()["misses"] == 1


def test_ttl_is_set_on_every_key(redis_client, prefix):
    cache = RedisCache(redis_client, prefix, ttl_seconds=120)

    cache.set("k", "v")

    assert 0 < redis_client.ttl(f"{prefix}:k") <= 120


def test_unreadable_entry_is_a_miss_not_a_crash(redis_client, prefix):
    cache = RedisCache(redis_client, prefix, dumps=dump_answer, loads=load_answer)
    redis_client.set(f"{prefix}:old", b"not json from an older version")

    assert cache.get("old") is None


def test_two_instances_share_one_cache(redis_client, prefix):
    # Like two API workers: one writes, the other reads.
    worker_a = RedisCache(redis_client, prefix, dumps=dump_answer, loads=load_answer)
    worker_b = RedisCache(redis_client, prefix, dumps=dump_answer, loads=load_answer)

    worker_a.set("q", ("answer", ()))

    assert worker_b.get("q") == ("answer", ())


def test_the_apps_own_client_works(redis_client, prefix):
    # It has its own connection pool (fail_fast.py). The other tests use a plain one.
    client = create_redis_client(redis_url())
    assert client is not None
    cache = RedisCache(client, prefix)

    cache.set_many({"a": "1", "b": "2"})  # a pipeline
    assert cache.get_many(["a", "b"]) == [b"1", b"2"]
    assert cache.stats()["errors"] == 0


def test_a_login_is_shared_until_one_worker_deletes_it(redis_client, prefix):
    worker_a, worker_b = (
        RedisCache(redis_client, prefix, 30, dumps=dump_principal, loads=load_principal)
        for _ in range(2)
    )
    principal = Principal(uuid.uuid4(), uuid.uuid4(), Role.ADMIN)

    worker_a.set("login", principal)
    assert worker_b.get("login") == principal

    worker_b.delete("login")
    assert worker_a.get("login") is None


def test_a_login_with_an_unknown_role_is_a_miss(redis_client, prefix):
    cache = RedisCache(redis_client, prefix, dumps=dump_principal, loads=load_principal)
    stored = dump_principal(Principal(uuid.uuid4(), uuid.uuid4(), Role.ADMIN))
    redis_client.set(f"{prefix}:login", stored.replace("admin", "boss"))

    assert cache.get("login") is None


def test_cache_fails_open_when_redis_is_down():
    down = Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.2)
    cache = RedisCache(down, "test")

    cache.set("k", "v")  # must not raise

    assert cache.get("k") is None
    assert cache.stats()["errors"] == 2


# ---------- CachedEmbedder on Redis ----------


def test_second_embed_of_the_same_text_skips_the_model(redis_client, prefix):
    inner = CountingEmbedder()
    cache = RedisCache(redis_client, prefix, dumps=dump_vector, loads=load_vector)
    embedder = CachedEmbedder(inner, cache)

    first = embedder.embed(["lãi suất", "thời hạn vay"])
    second = embedder.embed(["thời hạn vay", "lãi suất", "hạn mức"])

    assert inner.embedded == ["lãi suất", "thời hạn vay", "hạn mức"]
    np.testing.assert_array_equal(second[0], first[1])
    np.testing.assert_array_equal(second[1], first[0])


# ---------- RateLimiter on Redis ----------


def test_two_limiters_share_one_count(redis_client, prefix):
    # Two API workers, one client: the limit is per client, not per worker.
    client = prefix  # unique per test, so the counter starts at 0
    worker_a = RateLimiter(3, redis=redis_client)
    worker_b = RateLimiter(3, redis=redis_client)

    results = [
        worker_a.check(client),
        worker_b.check(client),
        worker_a.check(client),
        worker_b.check(client),
    ]

    assert [result.allowed for result in results] == [True, True, True, False]


def test_rate_limit_keys_expire(redis_client, prefix):
    RateLimiter(5, redis=redis_client).check(prefix)

    keys = list(redis_client.scan_iter(match=f"{KEY_PREFIX}:{prefix}:*"))

    assert len(keys) == 1
    assert 0 < redis_client.ttl(keys[0]) <= 60


# ---------- Chat history on Redis ----------


def test_a_conversation_can_continue_on_another_worker(redis_client, prefix):
    worker_a = RedisSessionMemory(redis_client, namespace=prefix)
    worker_b = RedisSessionMemory(redis_client, namespace=prefix)

    worker_a.append_turn("alice:s1", "Hạn mức vay tối đa?", "80% giá trị tài sản.")

    assert worker_b.get("alice:s1") == [
        {"role": "user", "content": "Hạn mức vay tối đa?"},
        {"role": "assistant", "content": "80% giá trị tài sản."},
    ]


def test_the_llm_gets_the_last_messages_and_the_user_every_kept_turn(
    redis_client, prefix, monkeypatch
):
    monkeypatch.setattr(redis_memory, "KEPT_TURNS", 3)
    memory = RedisSessionMemory(redis_client, max_messages=4, namespace=prefix)
    chunk = RetrievedChunk("c1", "the text", "loan.pdf", page=2, score=0.9)

    for turn in range(1, 5):
        memory.append_turn("s", f"q{turn}", f"a{turn}", [chunk])

    assert memory.get("s") == [
        {"role": "user", "content": "q3"},
        {"role": "assistant", "content": "a3"},
        {"role": "user", "content": "q4"},
        {"role": "assistant", "content": "a4"},
    ]
    cited = [CitedSource("c1", "loan.pdf", page=2, score=0.9)]
    assert memory.turns("s") == [Turn(f"q{n}", f"a{n}", cited) for n in (2, 3, 4)]
    assert memory.turns("other") == []
    assert b"the text" not in b"".join(redis_client.lrange(f"{prefix}:s", 0, -1))


def test_turns_of_an_older_release_or_with_a_damaged_message(redis_client, prefix):
    memory = RedisSessionMemory(redis_client, namespace=prefix)
    question, reply = '{"role": "user", "content": "q"}', '{"role": "assistant", "content": "a"}'
    redis_client.rpush(f"{prefix}:s", question, "not json", question, reply)

    assert memory.turns("s") == [Turn("q", "a")]


def test_sessions_are_separate_and_expire(redis_client, prefix):
    memory = RedisSessionMemory(redis_client, ttl_seconds=600, namespace=prefix)

    memory.append_turn("alice:s1", "q", "a")

    assert memory.get("bob:s1") == []
    assert 0 < redis_client.ttl(f"{prefix}:alice:s1") <= 600


def test_the_chat_list_is_newest_first_and_only_the_users_own(redis_client, prefix):
    memory = RedisSessionMemory(redis_client, namespace=prefix)
    memory.append_turn("alice:s1", "first question", "a")
    memory.append_turn("bob:s9", "not hers", "a")
    memory.append_turn("alice:s2", "other chat", "a")
    memory.append_turn("alice:s1", "follow-up", "a")

    chats = memory.list_sessions("alice")

    assert [(chat.session_id, chat.last_question) for chat in chats] == [
        ("s1", "follow-up"),
        ("s2", "other chat"),
    ]
    assert len(memory.list_sessions("alice", limit=1)) == 1


def test_a_deleted_chat_does_not_come_back(redis_client, prefix, monkeypatch):
    memory = RedisSessionMemory(redis_client, namespace=prefix)

    def is_gone() -> bool:
        return not memory.turns("alice:s1") and not memory.list_sessions("alice")

    memory.append_turn("alice:s1", "q", "a")
    memory.append_turn("alice:s1", "q2", "a2", only_existing=True)
    assert len(memory.turns("alice:s1")) == 2

    assert memory.delete("alice:s1")
    assert not memory.delete("alice:s1")
    memory.append_turn("alice:s1", "late", "a", only_existing=True)
    assert is_gone()

    # Deleted between the check and the write.
    memory.append_turn("alice:s1", "q", "a")
    exists = Pipeline.exists

    def then_deleted(pipe, key):
        found = exists(pipe, key)
        memory.delete("alice:s1")
        return found

    monkeypatch.setattr(Pipeline, "exists", then_deleted)
    memory.append_turn("alice:s1", "late", "a", only_existing=True)
    assert is_gone()


def test_session_memory_fails_open_when_redis_is_down():
    down = Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.2)
    memory = RedisSessionMemory(down)

    memory.append_turn("s", "q", "a")  # must not raise

    assert memory.get("s") == []
    with pytest.raises(RedisError):
        memory.turns("s")  # an empty chat would be a lie
    with pytest.raises(RedisError):
        memory.delete("s")  # so would "deleted"


# ---------- Index sync between two processes ----------

AUDIT_DOC = """# Audit Policy

## Retention
Keep the audit trail for seven years after the account is closed.
"""

# Runs in a SEPARATE Python process, like `rag ingest` next to a running API:
# same documents and Chroma folder, its own memory.
INGEST_IN_ANOTHER_PROCESS = """
import sys
from pathlib import Path

from fakes import build_app, make_settings
from redis import Redis

from rag_assistant.retrieval import IndexVersionSync

workdir, redis_url, key, text = sys.argv[1:5]
app = build_app(make_settings(Path(workdir)))
(app.settings.documents_path / "audit_policy.md").write_text(text, encoding="utf-8")
app.ingestion.ingest()
IndexVersionSync(Redis.from_url(redis_url), app.retriever, app.store, key=key).publish()
print(app.retriever.index_version)
"""


def chunk_ids(results: list[dict]) -> list[str]:
    return [result["id"] for result in results]


def test_an_ingest_in_another_process_reaches_this_one(redis_client, prefix, indexed_app, tmp_path):
    api_process = indexed_app  # this test process plays the running API
    sync = IndexVersionSync(
        redis_client, api_process.retriever, api_process.store, key=f"{prefix}:index_version"
    )

    other = subprocess.run(
        [sys.executable, "-c", INGEST_IN_ANOTHER_PROCESS, str(tmp_path), redis_url(), sync.key, AUDIT_DOC],
        cwd=Path(__file__).parent,  # so the other process can import fakes
        env={**os.environ, "ANONYMIZED_TELEMETRY": "False"},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert other.returncode == 0, other.stderr
    new_version = other.stdout.strip().splitlines()[-1]

    # The new chunk reached the files: Chroma's SQLite part shows it at once...
    audit = next(r for r in api_process.store.get_all() if "audit trail" in r["text"])
    vector = api_process.embedder.embed([audit["text"]])[0]

    # ...but this process still searches its old in-memory copies.
    assert audit["id"] not in chunk_ids(api_process.store.dense_search(vector, 10))
    assert api_process.retriever.index_version != new_version

    assert sync.ensure_fresh() is True

    assert audit["id"] in chunk_ids(api_process.store.dense_search(vector, 10))
    assert api_process.retriever.index_version == new_version
    found = api_process.retriever.search("audit trail seven years")
    assert audit["id"] in [chunk.chunk_id for chunk in found]


# ---------- Job queue on Redis ----------


def test_jobs_come_out_in_order_and_survive_an_api_restart(redis_client, prefix):
    api_before_restart = RedisJobQueue(redis_client, namespace=prefix)
    first, second = Job.new("alice", "a.md"), Job.new("alice", "b.md")
    api_before_restart.submit(first)
    api_before_restart.submit(second)

    worker = RedisJobQueue(redis_client, namespace=prefix)  # another process
    claimed = [worker.claim(), worker.claim(), worker.claim()]

    assert [job.id if job else None for job in claimed] == [first.id, second.id, None]
    assert claimed[0] is not None and claimed[0].status == RUNNING


def test_a_crashed_workers_job_is_put_back_and_runs_again(redis_client, prefix):
    queue = RedisJobQueue(redis_client, namespace=prefix)
    job = Job.new("alice", ".")
    queue.submit(job)
    queue.claim()  # the worker process dies here, before finish()

    restarted = RedisJobQueue(redis_client, namespace=prefix)
    assert restarted.requeue_abandoned() == 1

    stored = restarted.get(job.id)
    assert stored is not None and stored.status == QUEUED

    again = restarted.claim()
    assert again is not None and again.id == job.id and again.attempts == 2


def test_requeued_jobs_go_back_to_the_front_of_the_line(redis_client, prefix):
    queue = RedisJobQueue(redis_client, namespace=prefix)
    first, second = Job.new("alice", "a.md"), Job.new("alice", "b.md")
    queue.submit(first)
    queue.submit(second)

    queue.claim()  # first is claimed; its worker dies
    queue.requeue_abandoned()

    claimed = queue.claim()
    assert claimed is not None and claimed.id == first.id


def test_two_workers_never_take_the_same_job(redis_client, prefix):
    # LMOVE is atomic: one job, one taker, however many processes ask at once.
    submitted = {Job.new("alice", f"{n}.md").id: None for n in range(40)}
    queue = RedisJobQueue(redis_client, namespace=prefix)
    for job_id in submitted:
        queue.submit(Job(id=job_id, client="alice", relative_path="x.md"))

    taken: list[str] = []
    lock = threading.Lock()

    def worker() -> None:
        own_queue = RedisJobQueue(redis_client, namespace=prefix)
        while (job := own_queue.claim()) is not None:
            with lock:
                taken.append(job.id)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert sorted(taken) == sorted(submitted)  # every job once, none twice


def test_finished_jobs_leave_the_claimed_list_and_expire(redis_client, prefix):
    queue = RedisJobQueue(redis_client, namespace=prefix)
    queue.submit(Job.new("alice", "."))
    job = queue.claim()
    assert job is not None
    job.succeed({"files": 1})

    queue.finish(job)

    assert redis_client.llen(queue.claimed_key) == 0
    assert 0 < redis_client.ttl(f"{queue.job_prefix}:{job.id}") <= JOB_TTL_SECONDS


def test_the_worker_heartbeat_lapses_unless_renewed(redis_client, prefix):
    worker = RedisJobQueue(redis_client, namespace=prefix)
    api = RedisJobQueue(redis_client, namespace=prefix)  # another process
    assert not api.worker_alive()

    worker.worker_heartbeat(0.3)
    assert api.worker_alive()

    time.sleep(0.5)  # a killed worker cannot clear it: it must lapse by itself
    assert not api.worker_alive()

    worker.worker_heartbeat(5)
    worker.worker_stopped()  # a clean stop clears it at once
    assert not api.worker_alive()


def test_unfinished_jobs_have_no_ttl_so_redis_never_evicts_them(redis_client, prefix):
    # volatile-lru evicts only keys WITH a TTL. A queued job whose record was
    # evicted would be dropped silently, so the TTL comes only at the end.
    queue = RedisJobQueue(redis_client, namespace=prefix)
    job = Job.new("alice", ".")
    key = f"{queue.job_prefix}:{job.id}"

    queue.submit(job)
    assert redis_client.ttl(key) == -1  # queued: no TTL

    claimed = queue.claim()
    assert claimed is not None and redis_client.ttl(key) == -1  # running

    queue.requeue_abandoned()
    assert redis_client.ttl(key) == -1  # back in the queue

    claimed = queue.claim()
    assert claimed is not None
    claimed.succeed({"files": 1})
    queue.finish(claimed)
    assert 0 < redis_client.ttl(key) <= JOB_TTL_SECONDS  # finished: kept 7 days


def test_queued_jobs_can_be_counted_and_found(redis_client, prefix):
    queue = RedisJobQueue(redis_client, namespace=prefix)
    alice, bob = Job.new("alice", "a.md"), Job.new("bob", "a.md")
    queue.submit(alice)
    queue.submit(bob)

    assert queue.queued_count() == 2
    found = queue.find_queued("alice", "a.md")
    assert found is not None and found.id == alice.id
    assert queue.find_queued("alice", "b.md") is None

    queue.claim()  # the worker starts Alice's job
    assert queue.find_queued("alice", "a.md") is None  # a running job is never reused
    assert queue.queued_count() == 1



# ---------- Queue observability on Redis ----------


def test_stats_read_the_queue_state_in_one_snapshot(redis_client, prefix):
    queue = RedisJobQueue(redis_client, namespace=prefix)
    assert queue.stats() == QueueStats(0, 0, 0, 0.0, 0.0, False)

    first, second = Job.new("alice", "a.md"), Job.new("alice", "b.md")
    first.created_at -= 120
    second.created_at -= 60
    for job in (first, second, Job.new("alice", "c.md")):
        queue.submit(job)
    queue.claim()  # first starts running
    queue.worker_heartbeat(5)

    stats = RedisJobQueue(redis_client, namespace=prefix).stats()  # the API process

    assert (stats.queued, stats.running, stats.dead_letter, stats.worker_alive) == (2, 1, 0, True)
    assert 60 <= stats.oldest_wait_seconds < 70  # LINDEX -1: the next to run
    assert 0 <= stats.current_run_seconds < 5


def fail_into_dead_letter(queue: RedisJobQueue, job: Job, failed_at: float | None = None) -> None:
    queue.submit(job)
    claimed = queue.claim()
    assert claimed is not None
    claimed.fail("boom")
    claimed.finished_at = failed_at or claimed.finished_at
    queue.finish(claimed, dead_letter=True)


def test_the_dead_letter_list_is_pruned_when_its_jobs_expire(redis_client, prefix):
    queue = RedisJobQueue(redis_client, namespace=prefix, ttl_seconds=60)
    old, recent = Job.new("alice", "a.md"), Job.new("alice", "b.md")

    # Failed longer ago than the TTL: every finish() prunes such entries.
    fail_into_dead_letter(queue, old, failed_at=time.time() - 120)
    fail_into_dead_letter(queue, recent)

    assert [job.id for job in queue.dead_letters()] == [recent.id]
    assert redis_client.zcard(queue.failed_key) == 1
    assert redis_client.ttl(queue.failed_key) == -1  # never evicted by volatile-lru


def test_retrying_a_dead_letter_on_redis(redis_client, prefix):
    queue = RedisJobQueue(redis_client, namespace=prefix)
    old = Job.new("alice", "a.md")
    fail_into_dead_letter(queue, old)
    listed = queue.find_dead_letter(old.id)
    assert listed is not None and listed.relative_path == "a.md"

    new = queue.retry_dead_letter(old.id, "bob")

    assert queue.find_dead_letter(old.id) is None  # its record is still there
    assert new is not None and new.client == "bob" and new.relative_path == "a.md"
    assert queue.dead_letters() == []
    assert queue.retry_dead_letter(old.id, "bob") is None
    assert redis_client.ttl(f"{queue.job_prefix}:{new.id}") == -1  # waiting: never evicted
    claimed = queue.claim()
    assert claimed is not None and claimed.id == new.id


def test_two_retries_at_once_queue_one_job(redis_client, prefix, monkeypatch):
    alice, bob = (RedisJobQueue(redis_client, namespace=prefix) for _ in range(2))
    old = Job.new("alice", "a.md")
    fail_into_dead_letter(alice, old)
    real_get, bobs_job = alice.get, []

    def get_while_bob_retries(job_id: str) -> Job | None:
        # Alice has seen the job on the list; Bob retries it before she writes.
        if not bobs_job:
            bobs_job.append(bob.retry_dead_letter(job_id, "bob"))
        return real_get(job_id)

    monkeypatch.setattr(alice, "get", get_while_bob_retries)

    assert alice.retry_dead_letter(old.id, "alice") is None
    assert bobs_job[0] is not None
    assert alice.queued_count() == 1


def test_a_dead_letter_whose_record_expired_leaves_the_list(redis_client, prefix):
    queue = RedisJobQueue(redis_client, namespace=prefix)
    old = Job.new("alice", "a.md")
    fail_into_dead_letter(queue, old)
    redis_client.delete(f"{queue.job_prefix}:{old.id}")

    assert queue.retry_dead_letter(old.id, "alice") is None
    assert redis_client.zcard(queue.failed_key) == 0
    assert queue.queued_count() == 0


def test_a_queued_job_without_a_record_is_counted_as_dropped(redis_client, prefix):
    queue = RedisJobQueue(redis_client, namespace=prefix)
    job = Job.new("alice", "a.md")
    queue.submit(job)
    redis_client.delete(f"{queue.job_prefix}:{job.id}")  # as if Redis evicted it
    before = REGISTRY.get_sample_value("rag_jobs_dropped_total") or 0.0

    assert queue.claim() is None

    assert REGISTRY.get_sample_value("rag_jobs_dropped_total") == before + 1
    assert redis_client.llen(queue.claimed_key) == 0
