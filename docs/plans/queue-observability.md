# Plan: ingest queue observability

Status: **built** on `feat/queue-observability` (2026-12-21). The "break it" checks in
section 11 ran on the Docker stack the same day and all passed (results and screenshots
in the README, Monitoring section). Written 2026-12-19.

One change from the plan: the external worker also runs the queue stats sampler.
Without it, its `/metrics` would serve the queue gauges as 0 (`rag_jobs_queue_up 0`,
`rag_jobs_workers_active 0`), and `max()` over both targets would raise
`IngestWorkerDown` and `IngestQueueUnreadable` whenever only the API is down.
Builds on: the background-jobs work on `feat/background-jobs`, including the
uncommitted worker heartbeat (`worker_heartbeat` / `worker_alive`). Commit that first.
Suggested branch: `feat/queue-observability`.

## Goal

Answer four questions in one glance at Grafana:

1. **Is the worker alive?**
2. **Is the queue keeping up?**
3. **Are jobs failing?**
4. **Which jobs need a human?**

Five rules keep it simple:

| Rule | Why |
|---|---|
| Measure the queue **from Redis**, not from the worker | When the worker dies, its own metrics die with it, at the exact moment you need the queue depth |
| `/metrics` **never waits on Redis** | `/metrics` is `async def`. A blocking Redis call there freezes the event loop, so `/health` stalls too and Docker restarts the API |
| Alert on **age**, not count | 50 small files queued at once is fine. One job waiting 15 minutes is not |
| Labels stay **bounded** | Never `job_id`, `client` or `path` as a label (rule already in `observability/metrics.py`) |
| One **`job_id`** links every log line | The API's "Ingest job queued" line carries both `request_id` and `job_id`; worker lines carry `job_id` |

## 1. What exists today

| Area | Today | Gap |
|---|---|---|
| Metrics | Prometheus scrapes `api:8000` only. HTTP, chat and step metrics | No job metric at all. In Docker the worker is its own process with no `/metrics` |
| Logs | Worker logs "Ingest job finished" with `job_id`, `status`, `attempts`, `seconds` | Alloy keeps only the `api` container, so **worker logs never reach Loki** in Docker |
| Failed jobs | `status=failed`, kept 7 days | No list of them. You can find one only if you already know its ID |
| Worker alive | Heartbeat key `rag:jobs:worker` (uncommitted) | Not exported as a metric |
| Hung job | README: "Not handled yet" | The heartbeat runs in its own thread, so it **keeps beating while a job hangs**. The heartbeat alone cannot catch a hang |
| Lost jobs | `claim()` logs a warning when a job's record is gone (expired, or evicted when Redis is full) | Not counted. A silent data-loss path |
| Alerts | `evaluation_interval` is set | No rule files |

Deploy modes matter:

| Mode | Where the worker runs | Where its metrics go |
|---|---|---|
| `INGEST_WORKER=thread` (default, `deploy/compose.prod.yml`) | A thread in the API | The API's `/metrics`. Nothing extra |
| `INGEST_WORKER=external` (`docker-compose.yml`) | The `worker` service | Its own small metrics server on port `9101` |

All PromQL below uses `sum()` / `max()` so it works in both modes.

## 2. How it fits together

```mermaid
flowchart TB
    subgraph API["API process"]
        S["Queue stats sampler<br/>reads Redis every 15 s"]
        M1["/metrics :8000<br/>queue gauges"]
    end
    subgraph W["Ingest worker (thread in API, or own process)"]
        WK["IngestWorker<br/>times jobs, counts outcomes"]
        M2["/metrics :9101<br/>job counters + histograms<br/>(external mode only)"]
    end
    R[("Redis<br/>queue · claimed · failed · worker heartbeat")]
    S -->|"LLEN, ZCARD, EXISTS"| R
    WK -->|"claim / finish"| R
    S --> M1
    WK --> M2
    P["Prometheus<br/>scrapes both + alert rules"] --> M1
    P --> M2
    G["Grafana<br/>Ingest jobs row"] --> P
    AL["Alloy<br/>api + worker logs"] --> L[("Loki")]
    G --> L
```

Two sources, each for what it knows best:

- **State** (how many waiting, how old, worker alive): the API **samples Redis** in a
  background thread every 15 s and sets gauges. `/metrics` only reads those gauges.
- **Events** (a job finished, how long it took, a retry): the **worker** counts them
  at the moment they happen.

## 3. Metrics

### The 8 requested metrics

| Metric | Name | Type | Measured where | PromQL |
|---|---|---|---|---|
| Queue depth | `rag_jobs_queued` | gauge | Sampler: `LLEN rag:jobs:queue` | `max(rag_jobs_queued)` |
| Job processing time | `rag_job_duration_seconds` | histogram | Worker: `finished_at - started_at` of jobs it ran | `histogram_quantile(0.95, sum by (le) (rate(rag_job_duration_seconds_bucket[1h])))` |
| Job failure rate | `rag_jobs_finished_total{outcome}` | counter | Worker, once per finished job | `sum(increase(rag_jobs_finished_total{outcome!="done"}[1h])) / clamp_min(sum(increase(rag_jobs_finished_total[1h])), 1)` |
| Retry count | `rag_jobs_retried_total` | counter | Worker: a claimed job with `attempts > 1` | `sum(increase(rag_jobs_retried_total[1h]))` |
| Queue waiting time | `rag_job_wait_seconds` | histogram | Worker: `started_at - created_at`, **first attempt only** | `histogram_quantile(0.95, sum by (le) (rate(rag_job_wait_seconds_bucket[1h])))` |
| Active workers | `rag_jobs_workers_active` | gauge (0/1) | Sampler: `EXISTS rag:jobs:worker` | `max(rag_jobs_workers_active)` |
| Throughput | (from `rag_jobs_finished_total`) | — | No new metric | `sum(rate(rag_jobs_finished_total[5m])) * 60` (jobs/min) |
| DLQ size | `rag_jobs_dead_letter` | gauge | Sampler: `ZCARD rag:jobs:failed` | `max(rag_jobs_dead_letter)` |

Notes:

- **One counter, four outcomes.** `outcome` is `done`, `not_found`, `error` or
  `gave_up` (a poison job that stopped the worker 3 times). Throughput, failure rate
  and failures-by-reason all come from this one counter.
- **Retries here mean crash recovery.** The worker never retries an exception; a job
  runs again only after a worker died mid-job and `requeue_abandoned()` put it back.
  So `rag_jobs_retried_total > 0` means "the worker crashed or was killed".
- **Wait time on the first attempt only.** A requeued job keeps its old `created_at`,
  so its second wait would include the first run.
- **Jobs per minute, not per second.** Ingest jobs take seconds to minutes; per
  second reads as 0.01.
- **`max()` for gauges.** With several API processes each one samples the same Redis,
  so `max` reports it once instead of adding it up.
- **Few jobs = noisy p95.** Show the average next to it:
  `sum(rate(rag_job_duration_seconds_sum[1h])) / sum(rate(rag_job_duration_seconds_count[1h]))`.

### Extras for this project

| Metric | Name | Type | Why |
|---|---|---|---|
| Oldest waiting job | `rag_jobs_oldest_wait_seconds` | gauge | The **best single "are we keeping up" signal**. Depth says how many; age says how bad. The alert uses this |
| Current job running for | `rag_jobs_current_run_seconds` | gauge | Catches a **hung job**: the heartbeat keeps beating, but this keeps climbing. 0 when idle |
| Jobs running | `rag_jobs_running` | gauge (0/1) | `LLEN rag:jobs:claimed`. `avg_over_time(rag_jobs_running[1h])` = how busy the one worker is |
| Dropped jobs | `rag_jobs_dropped_total` | counter | `claim()` found an ID with no record (expired, or evicted by `volatile-lru` when Redis is full). Should always be 0 |
| Queue readable | `rag_jobs_queue_up` | gauge (0/1) | 0 when the sampler cannot reach Redis. Without it, stale gauges look like "all fine" |

Buckets (both histograms): `1, 5, 15, 30, 60, 120, 300, 600, 1800, 3600` seconds.

Why worker utilization matters here: there is **exactly one worker by design**
(embedded Chroma allows one writer). If the queue grows while the worker is busy
~100% of the time, adding workers is not the fix. Faster ingest is (bigger embed
batches, a faster model, ingest off-peak).

### Sketch

```python
# jobs/queue.py: one call returns everything the sampler needs
@dataclass(frozen=True)
class QueueStats:
    queued: int
    running: int
    dead_letter: int
    oldest_wait_seconds: float   # 0 when the queue is empty
    current_run_seconds: float   # 0 when idle
    worker_alive: bool
```

| Field | RedisJobQueue | MemoryJobQueue |
|---|---|---|
| `queued` | `LLEN queue` | `len(_queue)` |
| `running` | `LLEN claimed` | `len(_claimed)` |
| `dead_letter` | `ZCARD failed` | `len(_dead)` |
| `oldest_wait_seconds` | `LINDEX queue -1` (claim takes from the right), then `now - created_at` | `_queue[0]` |
| `current_run_seconds` | `LRANGE claimed 0 -1`, `max(now - started_at)` | same over `_claimed` |
| `worker_alive` | `worker_alive()` | `worker_alive()` |

```python
# jobs/sampler.py: a thread in the API, started and stopped in lifespan like the worker thread
def run(self, stop: threading.Event) -> None:
    while True:
        try:
            record_queue_stats(self.queue.stats())   # sets the gauges, queue_up = 1
        except Exception:
            mark_queue_unreadable()                  # queue_up = 0, keep going
            logger.debug("Could not read queue stats", exc_info=True)
        if stop.wait(self.every_seconds):
            return
```

`record_queue_stats` lives in `observability/metrics.py` and takes plain values, so
`observability` still does not import `jobs`.

## 4. Dead-letter list (DLQ)

Not a second queue: a **Redis sorted set of failed job IDs**, `rag:jobs:failed`,
scored by `finished_at`.

| Question | Answer |
|---|---|
| What goes in? | Outcomes `error` and `gave_up`: failures a human must look at |
| What stays out? | `not_found`: the file was deleted before the job ran. The client sees the error; retrying cannot help |
| When is it added? | In `finish(job, dead_letter=True)`, in the **same MULTI** as saving the job, so the record and the DLQ entry never disagree |
| How does it shrink? | The same MULTI runs `ZREMRANGEBYSCORE failed 0 <now - 7 days>`: entries leave when their job records expire. `retry` also removes one |
| How do I look at it? | `local-rag jobs failed`: ID, finished time, attempts, path, error |
| How do I redrive one? | `local-rag jobs retry <id>`: submits a **new** job for the same path and removes the old ID from the set. The old job stays `failed` as history |

## 5. Logs

| Change | Where |
|---|---|
| Ship worker logs: regex `"api"` → `"api\|worker"` | `monitoring/alloy/config.alloy` |
| New line "Ingest job started": `job_id`, `attempts`, `wait_seconds` | `IngestWorker.run_once` |
| Add `outcome` and `wait_seconds` to "Ingest job finished" | `IngestWorker.run_once` |
| Dashboard variable `job_id` (like `request_id`), logs query `{service=~"api\|worker"} \| json \| job_id=~"$job_id"` | dashboard |

No `request_id` copied into the job: the "Ingest job queued" line already joins the two.
Search a `job_id` and you get the API line (with its `request_id`) plus every worker line.

## 6. Dashboard

One new row, **Ingest jobs**, in the existing `rag-api.json` (no second dashboard).

| Row | Panels |
|---|---|
| Stats | Queued · Running · Worker up · Oldest wait · DLQ size |
| Flow | Queue depth and running over time · Throughput (jobs/min) by outcome |
| Speed | p95 and average processing time · p95 wait time |
| Problems | Failures by outcome · Retries · Dropped jobs |
| Logs | Worker logs filtered by `$job_id` |

## 7. Alerts

New file `monitoring/alerts.yml`, loaded by Prometheus (`rule_files`). No Alertmanager
yet: firing alerts show at http://localhost:9090/alerts. Thresholds are a starting
point; tighten them from real data.

```yaml
groups:
  - name: ingest-queue
    rules:
      - alert: MetricsTargetDown          # if a scrape fails, every alert below goes silent
        expr: up{job=~"rag-api|rag-worker"} == 0
        for: 2m
      - alert: IngestQueueUnreadable
        expr: max(rag_jobs_queue_up) == 0
        for: 1m
      - alert: IngestWorkerDown
        expr: max(rag_jobs_workers_active) == 0
        for: 2m
      - alert: IngestQueueStuck          # age, not depth
        expr: max(rag_jobs_oldest_wait_seconds) > 900
        for: 5m
      - alert: IngestJobHung
        expr: max(rag_jobs_current_run_seconds) > 1800
      - alert: IngestJobsFailing
        expr: |
          sum(increase(rag_jobs_finished_total{outcome!="done"}[30m]))
            / sum(increase(rag_jobs_finished_total[30m])) > 0.25
          and sum(increase(rag_jobs_finished_total[30m])) >= 4
```

Give each rule `labels: {severity: ...}` and an `annotations.runbook` link to section 8.

## 8. Runbook: what the signals mean

| You see | Likely cause | Do |
|---|---|---|
| Depth ↑, workers active = 0 | Worker stopped or crashed | `docker compose ps worker`, worker logs, start it. Jobs wait safely meanwhile |
| Depth ↑, worker busy ~100%, duration normal | More work than one worker can do | Not more workers (one Chroma writer). Faster ingest, or spread the load |
| Current run ↑ for 30 min, no new logs | Hung job | Restart the worker. The job goes back to the queue with `attempts + 1` |
| Retries ↑ | Worker killed mid-job (out of memory, deploy past `stop_grace_period`) | Container restarts and memory; raise the grace period if deploys cause it |
| `outcome="gave_up"` | Poison file (crashes the parser every time) | `local-rag jobs failed`, inspect the file, fix or remove it |
| `outcome="error"` ↑ | Embedder, Chroma or disk problem | Worker logs for that `job_id` |
| Dropped > 0 | Job records evicted: Redis is full | Redis memory; raise `maxmemory` |
| Queue readable = 0 | Redis down | Ingest already returns 503; fix Redis |

## 9. How this breaks in production

Failure modes of the observability itself, and what this plan does about each:

| Trap | What goes wrong | In this plan |
|---|---|---|
| Queue gauges reported by the worker | Worker dies → depth disappears exactly when it matters | Sampler in the API |
| Redis call inside async `/metrics` | Redis slow → event loop blocked → `/health` fails → Docker restarts a healthy API | Sampler thread; `/metrics` reads memory only |
| `job_id` as a label | One time series per job, memory grows forever | IDs only in logs |
| Alert on depth | A big batch upload pages someone for nothing | Alert on oldest wait |
| Reading counters raw | Worker restart resets them to 0 | Always `rate()` / `increase()` |
| Stale gauges when Redis is down | Looks like an empty, healthy queue | `rag_jobs_queue_up` |
| Heartbeat as "healthy" | Heartbeat thread beats while the job hangs | `rag_jobs_current_run_seconds` |
| CLI-submitted jobs | `local-rag ingest` is short-lived; its counters vanish before a scrape | Count on the worker side and from Redis state, never in the submitter |
| Worker logs not shipped | Errors exist only in `docker logs worker` | Alloy keeps `api\|worker` |

## 10. Steps

Before editing: run GitNexus `impact` on `RedisJobQueue.finish`, `RedisJobQueue.claim`,
`IngestWorker.run_once` and the `JobQueue` Protocol (the repo's CLAUDE.md requires it).
`detect_changes` before each commit.

### Phase 1: measure

| # | Change | Files |
|---|---|---|
| 1 | New metrics, label pre-init, `record_job_*` and `record_queue_stats` helpers | `observability/metrics.py`, `observability/__init__.py` |
| 2 | `QueueStats` + `stats()` on the Protocol and both queues | `jobs/queue.py` |
| 3 | DLQ: `failed` sorted set, `finish(job, dead_letter=False)`, prune in the same MULTI | `jobs/queue.py` |
| 4 | Count dropped jobs in `RedisJobQueue.claim()` | `jobs/queue.py` |
| 5 | `_run()` returns the outcome; `run_once` records wait, retry, duration, outcome; DLQ for `error` / `gave_up`; new log fields | `jobs/worker.py` |
| 6 | `QueueStatsSampler` thread, started and stopped in `lifespan` | `jobs/sampler.py` (new), `api.py` |
| 7 | Worker metrics server: `prometheus_client.start_http_server(port)` in `run_worker_process` | `jobs/worker.py`, `config.py` (`WORKER_METRICS_PORT=9101`), `.env.example` |

Tests:

| Test | File |
|---|---|
| `stats()` counts queued / running / DLQ; oldest wait from `created_at` | `tests/test_jobs.py` |
| A done job adds 1 to `outcome="done"`; a crash-requeued job adds 1 retry; wait recorded only on attempt 1 (read counters with `REGISTRY.get_sample_value`, compare before/after) | `tests/test_jobs.py` |
| `error` and `gave_up` go to the DLQ; `not_found` does not | `tests/test_jobs.py` |
| Sampler: a queue whose `stats()` raises sets `queue_up=0` and the thread keeps going | `tests/test_jobs.py` |
| `GET /metrics` contains `rag_jobs_queued` | `tests/test_api.py` |
| `stats()` and DLQ prune against real Redis | `tests/test_redis_integration.py` |

### Phase 2: see

| # | Change | Files |
|---|---|---|
| 8 | Scrape `worker:9101` as job `rag-worker` | `monitoring/prometheus.yml` |
| 9 | Ship worker logs | `monitoring/alloy/config.alloy` |
| 10 | Ingest jobs row + `job_id` variable | `monitoring/grafana/dashboards/rag-api.json` |
| 11 | README: new panels in Monitoring; update the "Worker hangs" row in Background jobs (now visible and alerted, still not auto-killed) | `README.md` |

### Phase 3: act

| # | Change | Files |
|---|---|---|
| 12 | Alert rules + `rule_files` + mount into the Prometheus container | `monitoring/alerts.yml` (new), `monitoring/prometheus.yml`, `docker-compose.yml` |
| 13 | `local-rag jobs stats`, `jobs failed`, `jobs retry <id>` | `cli.py` |
| 14 | Runbook (section 8) in the README, linked from each alert | `README.md` |

## 11. Check it by breaking it

With `docker compose --profile monitoring up -d --build`:

| Do | Expect |
|---|---|
| `docker compose stop worker`, queue 3 ingests | Depth 3, oldest wait climbs, workers active 0, `IngestWorkerDown` fires after 2 min |
| `docker compose start worker` | Depth drains to 0, throughput shows 3 `done` |
| Queue a big file, `docker kill` the worker mid-job, start it | Retries +1, `attempts=2` in the job, then `done` |
| Make ingest raise (a corrupt PDF) | `outcome="error"`, DLQ 1, `local-rag jobs failed` lists it |
| `docker compose stop redis` | `queue_up` 0, `IngestQueueUnreadable` fires, `/health` still answers fast |

## 12. Decisions

| Decision | Instead of | Because |
|---|---|---|
| API samples queue state from Redis | Worker reports it | State must stay visible when the worker is dead |
| A sampler thread | Reading Redis inside `/metrics` | `/metrics` and `/health` must never block on I/O (Module 5) |
| One counter with an `outcome` label | Separate success and failure counters | One source for throughput, failure rate and reasons |
| DLQ = sorted set of IDs, pruned at 7 days | A separate failed-jobs queue | Records already live in `rag:jobs:job:<id>`; the set is only an index of them |
| Prometheus rules, no Alertmanager | Notifications now | Simple first. Add Alertmanager or Grafana alerting when someone must be paged |

## 13. Not now

- Alert notifications (Alertmanager, Slack, email).
- Redis memory and evictions as metrics (`redis_exporter`, one container, no code).
  Worth adding next: a full Redis is what drops job records.
- Automatic retry with backoff for transient errors (today only crashes retry).
- Killing a hung job automatically (a job timeout). This plan only makes it visible.
- Tracing (OpenTelemetry) across API → queue → worker.
- Correct HTTP counters with `WEB_CONCURRENCY > 1` (Prometheus multiprocess mode).
  Already true for the existing metrics; not specific to the queue.

## Done when

- [x] All 8 requested metrics and the 5 extras are on `/metrics` (API or worker)
- [x] Dashboard row shows them; worker logs searchable by `job_id`
- [ ] 6 alert rules load and fire in the "break it" checks. All 6 load. 4 fired live
      (`MetricsTargetDown`, `IngestWorkerDown`, `IngestJobsFailing`,
      `IngestQueueUnreadable`). `IngestQueueStuck` (15 min) and `IngestJobHung` (30 min)
      were not waited for
- [x] `local-rag jobs failed` and `jobs retry` work
- [x] Tests pass, coverage gate (85%) holds, pyright and ruff clean
- [x] README updated (Monitoring, Background jobs, runbook)
