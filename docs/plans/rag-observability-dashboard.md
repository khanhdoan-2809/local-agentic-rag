# Plan: RAG observability dashboard

Status: **plan only, nothing built.** Written 2026-12-31, from the code at `453ce81`.
Waiting for your answers in [section 2](#2-decisions-please-confirm).

## Goal

An admin can answer these four questions in the portal, also in production:

1. **Is it working?** Requests, failures, answers without a source, cost.
2. **Where does the time go?** Per stage, over time, and for one request.
3. **Did search find the right passages, and which part of search found them?**
4. **Did a change make it better or worse?** Two periods, or two evaluation runs.

**In one sentence:** the chat API already measures almost everything, but throws the detail away
after one log line. Save it in PostgreSQL, and show it in the admin portal.

## 1. What exists today

| Part | Today | What is missing |
|---|---|---|
| Time per stage | `timed()` measures `embed`, `dense`, `bm25`, `rerank`, `context`, `llm`, for Prometheus and the `Chat completed` log line | Which stage **failed**. RRF and the cache lookup are not timed |
| Tokens and model | One `usage_events` row per chat, shown per day on the **Usage** page | How long the chat took, and a price |
| Search details | The final 6 chunks and their reranker score | Vector distance, BM25 rank and RRF score are computed, then dropped |
| Kind of answer | `outcome = ok` for every chat that didn't crash | "Not found" and "no valid source" also count as `ok` |
| Answer cache | Hits and misses in Prometheus | Small talk counts as a miss, so the hit rate looks lower than it is |
| Embedding cache | `RedisCache` counts hits and misses in memory | Nothing reads those numbers |
| Evaluation | `evaluate.py` and `evaluate_answers.py` write JSON files | No page, no history. No LLM judge (phase 3 of [rag-evaluation.md](rag-evaluation.md)) |
| Prometheus, Loki, Grafana | On your PC only, with 7 days of data | **Production has none of them** |
| User feedback | Nothing | Everything |
| Admin portal | React 19, login, permissions, filters in the address, one chart, light and dark | Sidebar, theme switch, more kinds of charts |

Two facts limit the design:

- **The two servers share only the database.** The admin server can't reach Redis, Chroma or the
  chat API, on purpose ([admin plan, section 4](admin-portal-implementation-plan.md#4-architecture)).
- **The chat server has no memory left** for Prometheus or a tracing platform: 4 GB, and the models
  need about 3.

## 2. Decisions (please confirm)

| # | Question | Recommendation | Why | Not chosen |
|---|---|---|---|---|
| D1 | Where does it live? | **New pages in the admin portal** | Login, permissions, CSP, release and tests exist already | A separate app: a second login and a third thing to deploy |
| D2 | Where does the data come from? | **PostgreSQL**, one set of rows per chat | It exists in production, both servers reach it, and SQL gives exact P95 values and single requests | Prometheus: not in production, and it can't show one request |
| D3 | Question and answer text? | **Not saved**, except when a user rates an answer and agrees to send it | See below | Saving all text |
| D4 | Charts | **Own small SVG components**, like `DailyChart` | Five shapes are enough, and the CSP forbids libraries that add `<style>` tags | Recharts: the fallback, if the browser tests pass with it |
| D5 | Demo data | **A script fills the local database** | The real API and SQL are used, and the UI holds no numbers | Mock data in the UI: it hides broken queries |
| D6 | Faithfulness, relevancy, hallucination scores | **Only when the judge exists and is calibrated** | A number nobody can trust is worse than an empty place | Showing estimates under those names |

**D3 needs your decision most.** Your request asks for the user's question and the generated answer
in each trace. Three earlier decisions say no: admins have "no content access" ([auth.md](auth.md)),
`usage_events` never holds text, and logs hold only lengths. The recommendation keeps those promises and
still gives you the most useful texts: the bad answers, sent on purpose.

A trace without text still says something about the question, because it lists the passages that
were found. That is why it needs its own permission and is deleted after 30 days.

**This changes one earlier decision.** Section 9 of [rag-evaluation.md](rag-evaluation.md) says "own the
metrics, rent the UI", with Phoenix first. The portal now covers production, where Phoenix doesn't fit.
Phoenix stays the tool for reading full prompts on your PC (step 7).

## 3. How it works

```mermaid
flowchart TD
    Q["Chat request"] --> T["timed() and the retriever<br/>note each step in memory"]
    T --> A["Answer is ready"]
    A --> W["Save once, at the end<br/>1 usage row, its steps, its searches"]
    H["Health thread in the chat API<br/>one sample per minute"] --> D
    W --> D[("PostgreSQL")]
    E["Evaluation runs<br/>imported from JSON"] --> D
    D --> API["Admin API<br/>totals, P95, one trace"]
    API --> P["Admin portal"]
```

Rules for the recording:

- **It never fails a chat.** Like `UsageLog` today: a write error is a warning in the log.
- **Two transactions.** The usage row first, then the trace. A broken trace must not lose the usage row.
- **Nothing is written during the LLM call.** The pool has 5 connections, plus 5 extra.
- **The step list is one shared object in a `ContextVar`,** as `_timings` and `LLMUsage` are now, so
  steps noted inside a LangGraph node still reach the request.
- **`Retriever.search()` keeps its signature.** The ranks go into the trace, not into `RetrievedChunk`,
  so cached answers stay valid and `ANSWER_CACHE_VERSION` stays 1.

## 4. Data

`deploy/create-tables.sql` and `rag_shared/db/models.py` change together. All new columns can be empty,
so the previous release keeps working.

```text
usage_events            exists, kept forever. New columns:
  request_id TEXT       finds the log lines. The client may choose it: not unique, no proof
  duration_ms INT
  result TEXT           answered | not_found | no_valid_citation | no_response | empty_index | small_talk
  cache_status TEXT     hit | chat_hit | miss | chat_miss | off | not_checked
  failure_reason TEXT   request_deadline | llm_timeout | the exception's class name

chat_steps              30 days. One row per run of a step
  id, event_id FK (delete with the event), created_at, position
  step TEXT             cache | embed | dense | bm25 | fuse | rerank | context | llm
  started_ms, duration_ms
  error_type TEXT       empty = it worked
  input_tokens, output_tokens      only for llm

chat_searches           30 days. One row per search, 1 to 3 per chat
  id, event_id FK, created_at, position, index_version
  asked_by TEXT         code (the first search) | model (it searched again)
  dense_found, bm25_found, found_by_both, kept INT
  best_distance, best_rerank_score REAL
  candidates JSONB      per chunk: ID, file, page, distance, rank in each list, reranker score, kept, cited

health_samples          30 days. One row per minute from the chat API
  id, taken_at, process, checks JSON, numbers JSON

chat_feedback           the score is kept, the text is emptied after 90 days
  id, created_at, event_id FK, user_id FK, rating, reason
  question TEXT, answer TEXT       only with the user's consent

eval_runs               kept forever
  id, created_at, kind, label, git_sha, dataset_hash, index_version, settings JSON, metrics JSON, results JSON
```

| Database user | Gets |
|---|---|
| `rag_chat` | `INSERT` on `chat_steps`, `chat_searches`, `health_samples`, `chat_feedback`. No `SELECT` |
| `rag_admin` | `SELECT` on all, `DELETE` on the three 30-day tables, `INSERT` on `eval_runs`, `UPDATE` only on the two text columns of `chat_feedback` |

- **Tried on 2026-12-31** in a throwaway PostgreSQL 17 database, with a small version of these tables: the insert
  of today's release still works, `rag_chat` can add steps but not read them, and `rag_admin` gets an exact P95
  and can delete old rows without touching `usage_events`.
- **Size:** 30 candidates are about 7 KB of JSON (measured). At 1,000 chats a day with one search each,
  30 days are about 0.2 GB. The database has 20 GB.
- **Deleting old rows:** one thread in the admin API, once a day. Nobody runs `auth cleanup`
  automatically today, and these tables grow much faster.
- **`health_samples` uses JSON** so that a new number needs no change to the table by hand.

## 5. Your list, item by item

**Now** = the data is there. **Step n** = comes with that step of [section 8](#8-steps).

### Overview

| Asked for | How | When |
|---|---|---|
| Requests, successful, failed | `usage_events.outcome`. Chats refused with "server busy" never get a row, so they are on the Health page | Now |
| Average and P95 latency | `duration_ms`. **Cached answers are shown apart:** they take milliseconds, the others up to a minute, and one average of both means nothing | Step 1 |
| Tokens in and out | `usage_events` | Now |
| Estimated cost | Tokens × a price list in `rag_admin`, with a start date per price | Step 1 |
| Retrieval success rate | **Replaced by "answers with a valid source"** (see the box below) | Step 1 |
| Cache hit rate | Hits ÷ chats where the cache was checked, without small talk | Step 1 |
| Average feedback score | `chat_feedback` | Step 5 |

> **"Empty retrieval rate" would always show 0%.** Vector search returns the nearest chunks even when
> nothing fits. Tested on 2026-12-31 with a real Chroma index: "zzz qqq xxx" gets 6 passages, like a real
> question. A panel that can't turn red is no monitoring. These numbers can: chats that end in "not found",
> searches where BM25 finds nothing, and searches with a low best reranker score.

### Pipeline

| Stage in your request | Step in the app | When |
|---|---|---|
| Query processing | `cache`: read the chat history, look up the answer | Step 2 |
| Embedding, vector search, BM25 | `embed`, `dense`, `bm25` | Step 2 |
| RRF | `fuse` | Step 2 |
| Reranking, context, generation | `rerank`, `context`, `llm` | Step 2 |
| Response | Total time minus all steps, shown as "other" | Step 2 |

Per stage: runs, average, P95, error rate, spread of the times, and reasons for failures. A stage can run
three times in one chat, so "runs" is not "chats".

### Retrieval

| Asked for | How | When |
|---|---|---|
| Latency of vector, BM25, reranking | `chat_steps` | Step 2 |
| Number of documents, score distribution | `chat_searches`. The reranker gives raw scores that can be negative, **not 0 to 1**: take the chart's range from the data | Step 2 |
| Retrieval relevance | Live: the share of passages given to the model that the answer cites, a hint only. Real relevance needs labels: Evaluation page | Steps 2, 6 |
| Empty retrieval rate | Replaced, see the box above | Step 2 |
| Hybrid search | Cited passages found by vector only, BM25 only, or both | Step 2 |
| RRF ranking | Rank after RRF against rank after reranking, for cited passages. If they are the same, reranking (about 1.4 s on the laptop) buys nothing | Step 2 |

### LLM

| Asked for | How | When |
|---|---|---|
| Models, tokens, tokens per request, latency, errors, timeouts, cost by model | `usage_events` and `chat_steps` | Step 3 |
| Time per output token | Only as "output tokens per second of the whole call", which includes reading the prompt | Step 3 |
| Time to first token | **Not possible yet:** both LLM clients wait for the whole answer. Needs streaming in both, and one more AWS right (`bedrock:InvokeModelWithResponseStream`) | Later |

### Cache

| Asked for | How | When |
|---|---|---|
| Hit and miss ratio, over time | `cache_status`, for the answer cache | Step 3 |
| Hits of the embedding cache | The counters that `RedisCache` already has | Step 4 |
| Cache latency | The `cache` step | Step 3 |
| Effectiveness | Time and tokens saved: hits × the median of chats that missed. An estimate | Step 3 |
| Cached queries, evictions | Health samples. Redis counts evictions for **everything** in it, not per cache | Step 4 |
| Semantic cache | **The app has none**, only exact matches. No panel. For laws it is also risky: "12%" and "13%" look alike to an embedding | Not planned |

### One request

| Asked for | How | When |
|---|---|---|
| ID, model, tokens, time per stage, errors | `usage_events`, `chat_steps`, as a waterfall | Step 2 |
| Documents, similarity and reranking scores | `chat_searches.candidates`: file, page and scores, not the chunk's text | Step 2 |
| Question and answer | Their text only with the user's consent (D3) | Step 5 |

### Evaluation

| Asked for | What the app has | When |
|---|---|---|
| Context recall | Recall@6: 81% in the baseline | Step 6 |
| Context precision | Citation precision: 49% in the first answer run. Not the same: it counts cited passages, not all that were found | Step 6 |
| Answer correctness | Key facts found: 82% in that run. Shows that the right thing is there, not that nothing wrong is | Step 6 |
| Hallucination hints | Answers without a valid source, and answers to questions that have none | Step 6 |
| Faithfulness, answer relevancy | Need the judge: phase 3 of [rag-evaluation.md](rag-evaluation.md) | After phase 3 |
| Compare configurations and models | Two runs side by side, with the questions that changed | Step 6 |

Trends connect only runs with the same questions and the same index. Another `dataset_hash` or
`index_version` starts a new line, or new documents would look like a quality change.

### Health, filters, reports

| Asked for | How | When |
|---|---|---|
| API availability | Minutes with a sample ÷ all minutes. **No sample for 3 minutes = critical** | Step 4 |
| CPU, memory, Redis, Chroma | Health samples, from `/proc` and `INFO`. No new package | Step 4 |
| LLM provider | Failed `llm` steps in the last 15 minutes. `/ready` checks only that AWS credentials exist. No calls = "unknown", not "healthy" | Step 4 |
| Throughput, error rate | `usage_events`, plus refused chats from the samples | Step 4 |
| Filters: date, model, stage, status | In the address, with `useFilters` | Steps 1, 2 |
| Compare periods | The same number of days just before, as "+12%" on each card | Step 1 |
| CSV | An endpoint, at most 10,000 rows | Step 3 |
| PDF | A print style, then the browser's "Save as PDF". No library | Step 3 |
| Real time | The Overview and Health pages ask again every 30 s. No WebSockets | Steps 1, 4 |

## 6. Admin API

All `GET`, under `/api/v1/admin`, in the existing error format. Each step raises the minor number of
`ADMIN_CONTRACT_VERSION`.

| Path | Permission | Returns |
|---|---|---|
| `/metrics/overview` | `usage:read` | Totals, the period before, one row per day or hour |
| `/metrics/stages`, `/retrieval`, `/llm`, `/cache` | `usage:read` | Numbers per stage, histograms, series |
| `/traces` | `traces:read` (new) | A page of requests. Filters: date, model, result, failed stage, minimum duration, user |
| `/traces/{id}` | `traces:read` | One request with its steps and searches |
| `/traces/export` | `traces:read` | CSV |
| `/system-health` | `usage:read` | Last sample, its age, series |
| `/evaluations`, `/evaluations/{id}` | `usage:read` | Runs, one run per question |

The chat API gets one addition, in step 5: `answer_id` in the chat response and `POST /api/v1/feedback`.

**Rules for the numbers**

- **P95 comes from the raw rows** of the whole period (`percentile_cont`), never from an average of
  daily P95 values.
- **Every rate comes with its count.** Under 20 chats: no colour and no P95, because one slow chat would
  decide it.
- **Healthy, warning or critical is decided in the API,** from one table of limits. The portal only draws
  it, always with a word next to the colour.

First limits. They are guesses: set them again after a week of real data.

| Number | Warning | Critical |
|---|---|---|
| Failed chats | over 2% | over 10% |
| P95 without cache, compared with `REQUEST_TIMEOUT_SECONDS` | over 50% | over 80% |
| Answers without a valid source | over 5% | over 15% |
| Age of the last health sample | over 2 min | over 3 min |

## 7. Portal

```text
Sidebar                   Page
  Observability
    Overview              6 cards with the change to the period before, chats and latency over time
    Pipeline              the stages as a row, coloured by state. A click shows times and errors
    Retrieval             where cited passages came from, scores, weak searches
    LLM                   tokens, speed, errors, cost by model
    Cache                 hit rate over time, time and tokens saved
    Requests              table with filters. A click opens the waterfall of one request
    Evaluation            runs, compare two
    Health                one card per part, with the age of its data
  Accounts
    Users, Usage, Audit log    unchanged
```

| Part | Plan |
|---|---|
| New components | `MetricCard`, `StatusBadge`, `LineChart`, `Histogram`, `Waterfall`, `CompareToggle`. `DailyChart` becomes the general `BarChart` |
| Data | Every component gets its data as props. Only pages call the API |
| Loading, empty, error | One `QueryState` wrapper, taken from what `PagedTable` does now |
| Theme | System, light or dark. The colours already use `light-dark()`, so the switch only sets `color-scheme` |
| Small screens | Sidebar folds below 1024 px. Tables scroll inside their card |
| Accessibility | Each chart has "Show as a table", like the Usage page |
| Small costs | One chat with 3,000 tokens in and 200 out costs about $0.0002 on Nova Micro. Show cost **per 1,000 chats** ($0.18), or every card says $0.00 |

## 8. Steps

Each step is one pull request and useful alone. **After step 2 you have most of the value:** slow stages,
bad searches and single requests are visible. Decide then whether to go on.

```mermaid
flowchart TD
    S1["1 Overview<br/>size M"] --> S2["2 Pipeline, retrieval, requests<br/>size L"]
    S2 --> S3["3 LLM, cache, reports<br/>size M"]
    S1 --> S4["4 Health<br/>size M"]
    S1 --> S5["5 Feedback<br/>size M"]
    S1 --> S6["6 Evaluation<br/>size M"]
    S2 --> S7["7 OpenTelemetry to Phoenix<br/>size S, optional"]
```

### Step 1. Overview

- [ ] The new `usage_events` columns, filled for good, failed and rejected chats
- [ ] Move the names of the fixed replies (`OUTCOMES`) from `answer_evaluation.py` to the agent, so live
      numbers and the evaluation use the same words
- [ ] `/metrics/overview`, the price list, the limits
- [ ] Sidebar, theme switch, Overview page, comparison with the period before
- [ ] `tools/seed_traces.py`: 30 made-up days with a slow day and a bad day. It refuses any database that is
      not on `localhost`

**Done when** a test shows that "not found" doesn't count as answered, that small talk doesn't change the hit
rate, and that P95 of a known set of rows is right.

### Step 2. Pipeline, retrieval, requests

- [ ] `timed()` also notes the start and the error, and counts `rag_step_failures_total{step}`
- [ ] New steps `cache` and `fuse`, in `STEPS`, Grafana and the README's table
- [ ] `HybridRetriever.search()` notes every candidate with its ranks
- [ ] `chat_steps`, `chat_searches`, their rights, the daily deletion
- [ ] Permission `traces:read`, the three endpoints, three pages

**Done when** a chat with two searches shows both in the waterfall, a chat that times out shows the failed `llm`
step, no new row contains question or answer text, and a chat still answers when the new tables are missing.

> GitNexus rates a change to `timed()` as **CRITICAL**: 5 direct callers (both LLM clients, the retriever, two
> places in the agent). Keep its signature. The index is one commit behind: run `analyze` first.

### Step 3. LLM, cache, reports

- [ ] The two pages, from data that exists after step 2
- [ ] CSV export. A cell that starts with `=`, `+`, `-` or `@` gets a `'` in front, or Excel runs it as a formula
- [ ] Print style

**Done when** the sum of the cost by model equals the cost on the Overview page.

### Step 4. Health

- [ ] A thread in the chat API, like `QueueStatsSampler`, writes one sample per minute. It never runs inside
      `/health` or `/metrics`
- [ ] Hits and misses of both caches, saved keys, evictions, memory, CPU, chunks, queue, refused chats
- [ ] The Health page. Old data is grey, never green

**Done when** stopping Redis shows Redis as critical within 2 minutes, and stopping the chat API shows the API as
critical within 5 minutes. If the database itself is down, the portal is too: that needs an outside check.

### Step 5. Feedback

- [ ] `answer_id` in the chat response, `POST /api/v1/feedback`, contract version up
- [ ] Thumbs up and down on the chat page, a reason, and "Send my question and this answer to the admins", **off by default**
- [ ] Every click adds a row and the last one counts, because `rag_chat` can't read or change them
- [ ] Ratings count only when the chat belongs to the same user

**Done when** a rating without consent stores no text, and a rating for someone else's `answer_id` changes no number.

### Step 6. Evaluation

- [ ] `local-rag-admin eval import <file>`: reads the JSON of both evaluation tools
- [ ] List of runs, one run, two runs side by side

**Done when** the import of `baseline.json` shows the same numbers as the file, and comparing runs with different
questions is refused, as `evaluate.py --compare` does.

### Step 7. Optional: OpenTelemetry

- [ ] `timed()` also opens a span, off by default. Phoenix on your PC shows full prompts. Later, Tempo or
      another tool gets the same data by configuration

`opentelemetry-sdk` is already installed through Chroma, but would become a dependency of our own: ask first.

**Every step also needs:** `create-tables.sql` run by hand as `rag_owner` before the new containers start,
`export_openapi.py` and `npm run types`, tests, the README, and the project checks (ruff, pyright, pytest, `npm run check`,
unit and browser tests).

**And the go-live (M7)?** It doesn't have to wait for this. But if step 2 is in the first release, even the first
production chats have traces.

## 9. How this breaks in production

| Failure | Effect | Guard |
|---|---|---|
| New code starts before `create-tables.sql` ran | Usage rows are lost, chats still work | The README's order, and the warning in the log |
| The database is slow | Each chat waits for the write at its end | One short write. Measure it: over 50 ms, move it to a background thread |
| Trace tables grow | Disk full, and then login stops too | Deletion after 30 days, table size on the Health page |
| Sampling thread dies | The API looks dead but works | The page says "no data since", next to the time of the last chat |
| Several API processes | One sample per process and minute | Samples carry the process. Production runs one |
| Prices change | Wrong cost | Prices have a start date, and the UI says "estimated" |
| Private documents arrive (auth.md, phase 7) | Traces would show admins the names of private files | Store only the ID for a chunk with an owner. **Must be done before private uploads** |
| Nobody looks at the dashboard | Problems stay unseen | Not solved here: there are no alerts in production |

## 10. Not in this plan

| Left out | Add it when |
|---|---|
| Alerts by email or chat | There is an email service or a chat webhook. The limits in section 6 are the rules for it |
| Time to first token | The chat page streams its answers. Today a user sees the whole answer at once, so the number helps nobody |
| Prometheus and Grafana in production | The chat server gets more memory |
| Saving all questions and answers | You change D3. Then users must be told first |
| Live A/B tests of two configurations | There are enough users for a result that means something |
