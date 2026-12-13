# Local Agentic RAG

[![CI](https://github.com/khanhdoan-2809/local-agentic-rag/actions/workflows/ci.yml/badge.svg)](https://github.com/khanhdoan-2809/local-agentic-rag/actions/workflows/ci.yml)

Ask questions about your own PDF, DOCX, TXT, and Markdown files, fully on your machine.

- **Chat model:** Ollama + Qwen 2.5 7B
- **Embeddings & reranker:** Sentence Transformers
- **Vector database:** ChromaDB
- **Cache:** Redis (or in-memory)
- **API:** FastAPI
- **Chat UI:** Streamlit
- **Monitoring:** Prometheus, Loki, Alloy and Grafana

![Grafana dashboard for the RAG API](docs/images/grafana-dashboard.png)

## How it works

**1. Ingest documents**

```mermaid
flowchart TD
    A["Documents<br/>PDF / DOCX / TXT / MD"] --> B["Load + Chunk"]
    B --> C["Embed<br/>BAAI/bge-m3 (multilingual)"]
    C --> D[("ChromaDB")]
    D --> E["BM25 keyword index"]
```

**2. Answer a question**

```mermaid
flowchart TD
    A["Question"] --> S{"Small talk?<br/>exact match only"}
    S -->|yes| R["Fixed reply<br/>no LLM, a few ms"]
    S -->|no| C["Search with the question<br/>Dense + BM25 → RRF → rerank"]
    C --> B["Agent<br/>Qwen 2.5"]
    B -->|needs more| C2["Search again<br/>with its own query"]
    C2 --> B
    B --> V{"Cites a passage<br/>it was given?"}
    V -->|yes| E["Answer + cited sources"]
    V -->|no| F["Fixed reply<br/>not the model's text"]
```

- Small talk ("hi", "tên bạn là gì", "cảm ơn") gets a fixed reply without the LLM. Only an exact whole-message match counts, so "chào bạn, lãi suất vay là bao nhiêu?" still goes to the agent.
- Every other question is searched first, by the code, with the question itself. The model never decides whether to look at the documents; it can only search again with its own query (up to 3 searches in total, `MAX_AGENT_TOOL_CALLS`).
- An answer is shown only if it cites a passage that was actually retrieved. Otherwise the user gets a fixed message, such as "Không tìm thấy thông tin này trong tài liệu.", and the model's own words are dropped, so it can't add a guess from general knowledge. Fixed messages are not kept in the chat history, because a small model that sees an earlier "not found" tends to repeat it.
- With no documents ingested, the reply says so and asks you to click **Nạp tài liệu**, without calling the LLM.
- Hybrid search finds passages by meaning (dense) and by exact words (BM25).
- The reranker puts the best passages first.
- Embeddings and answers are cached, so repeated work is fast (see [Caching](#caching)).

## Quick start

Requirements: **Python 3.11+** and **Ollama**.

```powershell
ollama pull qwen2.5:7b

py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"

Copy-Item .env.example .env
```

In `.env`, set `API_KEYS` to a real key (or leave it empty to turn auth off for local use):

```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Put your files in `data/documents/`, then:

```powershell
local-rag ingest                                   # index documents
local-rag ask "What documents are required for a loan application?"
local-rag eval                                     # check retrieval quality
pytest                                             # run tests
```

Redis is optional. Without `REDIS_URL`, caches live in memory (see [Caching](#caching)).

## Run the API

```powershell
uvicorn rag_assistant.api:app --reload --port 8000
```

Open `http://127.0.0.1:8000/docs`.

| Endpoint | Auth | Purpose |
|---|---|---|
| `GET /health` | No | Status and chunk count |
| `GET /ready` | No | Checks vector store (at least one chunk), Ollama model and model warm-up |
| `GET /metrics` | No | Prometheus metrics (counts and timings only) |
| `POST /api/ingest` | Yes | Index files in `data/documents` |
| `POST /api/chat` | Yes | Ask a question |

Send the key in the `X-API-Key` header. Send an optional `X-Request-ID` header to follow a request through the logs; the API returns it in the response. A chat that runs longer than `REQUEST_TIMEOUT_SECONDS` (default 180) returns 504. Too many requests from one client return 429 (see [Rate limiting](#rate-limiting)).

When it starts, the API loads its models in the background, and `/ready` returns 503 until they are loaded. See [Response time](#response-time).

## Run with Docker

```powershell
docker compose up --build
```

This starts the API, Redis and the chat UI. Ollama runs on your host by default; to run it in Docker too, add `--profile ollama`.

The Chroma database in Docker starts empty, so index the sample documents once:

```powershell
Invoke-RestMethod -Method Post -Uri http://localhost:8000/api/ingest -Headers @{ "X-API-Key" = "<your key>" } -ContentType "application/json" -Body '{}'
```

On the first start, the API downloads about 3 GB of models into the `hf-cache` volume while it warms up. This can take a long time (about 25 minutes in one test); later starts take about 35–40 s. Follow it with `docker compose logs -f api` and wait for `Warm-up finished`.

The `local-rag` command is not installed in the API image. To run the CLI inside the container, use `python -m rag_assistant.cli`:

```powershell
docker compose exec api python -m rag_assistant.cli eval
```

## Response time

The models run on the CPU, and loading them is the slowest step. The API loads them ahead of time, so a question never has to wait for that:

| What | How | Setting |
|---|---|---|
| Keep the chat model loaded | Every LLM call asks Ollama to keep the model in memory. Without this, Ollama unloads it after 5 idle minutes and the next question waits about 15 s to load it again. | `LLM_KEEP_ALIVE` (default `-1` = forever) |
| Load models at start | The API loads the chat, embedding and reranker models in the background when it starts. `/ready` returns 503 with `"warmup": "running"` until they are loaded. | `WARMUP_ON_STARTUP` (default `true`) |
| Skip the LLM for small talk | Greetings, "what is your name" and thanks get a fixed reply, in Vietnamese or English. | none (phrases are in [`small_talk.py`](src/rag_assistant/agent/small_talk.py)) |

Measured on a laptop CPU (AMD Ryzen 7, no GPU):

| Request | Before | Now |
|---|---|---|
| "hi" after 5+ idle minutes | 18 s (the model reloads) | a few ms (small talk) |
| First document question after a restart | 30–70 s extra to load the embedding and reranker models | no extra wait |
| A document question | 79 s (one LLM call to decide to search, one to answer) | 37–74 s (searched first in code, so one LLM call) |

Almost all of a document question's time is the LLM, which reads the retrieved passages (6 by default, `FINAL_TOP_K`) and writes the answer at about 10 tokens per second. Every question that isn't small talk is searched, so a chat question such as "Bạn khỏe không?" also takes this long.

### Time per step

Every chat measures each step of the request:

| Step | Name in `timings_ms` | What it does |
|---|---|---|
| 1. Query embedding | `embed` | Turns the question into a vector (`bge-m3`) |
| 2. Search | `dense` + `bm25` | Finds chunks by meaning in ChromaDB, and by keywords with BM25 |
| 3. Reranking | `rerank` | The cross-encoder scores each found chunk against the question and keeps the best |
| 4. Context construction | `context` | Builds the LLM prompt: system prompt, chat history, question and the found passages |
| 5. LLM inference | `llm` | The LLM writes the answer. If it searches again, steps 1–4 run again and the times add up |

Measured on a laptop CPU (AMD Ryzen 7, no GPU), each question in a new chat, answer cache off:

| Question | embed | dense | bm25 | rerank | context | llm | Total |
|---|---:|---:|---:|---:|---:|---:|---:|
| Khoản cho vay có mức giá trị nhỏ là bao nhiêu tiền? | 426 ms | 5 ms | 4 ms | 1.4 s | < 1 ms | 54.3 s | 56.2 s |
| Ngân hàng có được cho vay để mua vàng miếng không? | 169 ms | 4 ms | 3 ms | 1.3 s | < 1 ms | 7.1 s | 8.6 s |
| Cá nhân bao nhiêu tuổi thì được vay vốn ngân hàng? | 167 ms | 4 ms | 3 ms | 1.5 s | < 1 ms | 49.5 s | 51.1 s |

- **The LLM is 83–97% of the time.** It writes about 10 tokens per second, so a long answer is slow and a short one is fast: the gold-bar answer is one sentence.
- **Reranking is next, at about 1.4 s.** The cross-encoder scores up to 30 found chunks (`RERANK_CANDIDATES`). A lower number is faster, but the right chunk may then be dropped before it is scored.
- **Search and context take milliseconds.** Embedding is about 0.2 s, or about 0.1 ms when the question's vector is already in the [embedding cache](#caching).

Where to see the times (for developers; the chat UI and the `/api/chat` response don't show them):

- **Logs:** the `Chat completed` line has `timings_ms`, for example `{"embed": 169.4, "dense": 3.5, "bm25": 2.7, "rerank": 1293.7, "context": 0.0, "llm": 7117.7}`. A cache hit or small talk has `{}`, because no step ran.
- **CLI:** `local-rag ask "..."` prints a `Timings:` list and the total. The first question after the CLI starts also includes loading the models.
- **Grafana:** **Average time per step** lists the steps slowest first, over the selected time range. **p95 step latency** shows them over time (see [Monitoring](#monitoring)). Startup warm-up adds one `llm` call, and a question asked while the models are still loading makes `embed` and `rerank` look slow.

### Long chats

Long chats get slower, because earlier answers are sent to the LLM too. In one test, the 5th question in the same chat hit `LLM_TIMEOUT_SECONDS` (120 s) and the API returned 504; the same question in a new chat took 53 s.

### Other notes

- **Memory:** a loaded `qwen2.5:7b` uses about 5 GB of RAM. To free it when idle, set `LLM_KEEP_ALIVE=30m` (unload after 30 idle minutes).
- **Logs:** `Chat completed` has `small_talk: true` for fixed replies, and `timings_ms` shows how long each step took (see [Time per step](#time-per-step)). `Warm-up finished` shows how long each model took to load.
- **Assistant name:** the assistant calls itself "Trợ lý tài liệu" ("Document Assistant"). To rename it, change `ASSISTANT_NAME_VI` and `ASSISTANT_NAME_EN` in `small_talk.py`; the system prompt uses them too.
- **Windows without Docker:** use `http://127.0.0.1:11434/v1` for `OLLAMA_BASE_URL`. `localhost` can add up to about 2 s per new connection on Windows.

## Caching

A cache keeps the result of work the app has already done, so the same work is not done twice. Caching makes **repeated** work fast. It does not make a new question faster: that time is the LLM (see [Response time](#response-time)).

| Cache | Stores | Used for | Saves |
|---|---|---|---|
| **Answer cache** | question → answer and its sources | Asking the same question again | The whole request, with no search and no LLM: 37–110 s becomes a few ms |
| **Embedding cache** | text → vector | The vector of each question, and the chunk vectors when a file is ingested | About 0.2–0.4 s per repeated question. When you edit a file, chunks whose text did not change are not embedded again |
| **Ollama prompt cache** (inside Ollama, not this app) | The system prompt and tool definitions, already read by the model | Every LLM call starts with the same text, so Ollama reads only the new part | About 5 s per LLM call on a laptop CPU. The startup warm-up fills it |

### When a repeated question is a cache hit

It must be the same question: case and extra spaces don't matter, but other words do. "Khoản vay nhỏ tối đa bao nhiêu?" is a different question from "Khoản cho vay có mức giá trị nhỏ là bao nhiêu tiền?", so it is a miss.

| Asked again in | Cache hit? |
|---|---|
| The same chat | Always |
| Another chat | Only if it was first asked before any other document question in its chat. Small talk such as "hi" does not count. |

Why the second rule: an answer given later in a chat may depend on the earlier turns. "Còn quỹ tín dụng nhân dân thì sao?" means something different in every chat, so that answer is kept for its own chat only.

Never cached: "Không tìm thấy thông tin này trong tài liệu." and the other fixed replies (the next try may work), and small talk (already instant).

### When saved answers stop being used

Everything that can change an answer is part of the cache key, so the cache never returns an out-of-date answer:

| What happens | Result |
|---|---|
| Ingest adds, edits or removes a document | Every saved answer misses: the key includes a fingerprint of the indexed chunks |
| `OLLAMA_MODEL` or the system prompt changes | Every saved answer misses |
| 7 days pass | The answer expires (`ANSWER_CACHE_TTL_SECONDS`) |
| Redis reaches 256 MB (in Docker) | Redis removes the least recently used entries |

### Where the caches live

- **With `REDIS_URL`** (Docker sets it): in Redis. All API workers share it, and it survives API restarts. If Redis is down, every lookup is a miss: the app gets slower, never broken.
- **Without `REDIS_URL`:** in the API's memory, and lost on restart. The size settings cap the number of entries; the least recently used are removed first.

| Setting | Default | Meaning |
|---|---|---|
| `REDIS_URL` | empty | Empty = caches in memory |
| `ANSWER_CACHE_SIZE` | `256` | `0` turns the answer cache off. Otherwise, the most answers kept in memory (Redis ignores it) |
| `ANSWER_CACHE_TTL_SECONDS` | `604800` (7 days) | How long an answer is kept |
| `EMBEDDING_CACHE_SIZE` | `2048` | The most vectors kept in memory (Redis ignores it) |
| `EMBEDDING_CACHE_TTL_SECONDS` | `604800` (7 days) | How long a vector is kept |

An `.env` copied from an older `.env.example` may still have `ANSWER_CACHE_TTL_SECONDS=3600` (1 hour).

### How to see it

- **Chat UI:** the status line says **Từ bộ nhớ đệm** instead of **Câu trả lời mới**, and **Activities** shows "Lấy câu trả lời từ bộ nhớ đệm".
- **Logs:** `Chat completed` has `cache_status`:

  | Value | Meaning |
  |---|---|
  | `hit` | Answered from the cache shared by all chats |
  | `chat_hit` | Answered from this chat's cache (the same question earlier in this chat) |
  | `miss` | Not in either cache, so the agent searched and answered |
  | `chat_miss` | The chat already had a document question, so only this chat's cache was checked |
  | `off` | `ANSWER_CACHE_SIZE=0` |
  | `not_checked` | Small talk, or no documents are indexed |

- **Grafana:** the **answer cache hit ratio** panel (see [Monitoring](#monitoring)).

## Chat UI

Open `http://localhost:8501` to chat with your documents in the browser.

![Streamlit chat UI with an answer, numbered citations and sources](docs/images/streamlit-ui.jpg)

Each answer shows:
- the answer, with citations numbered `[1]`, `[2]`... that match the **Sources** list;
- a status line: **Câu trả lời mới** (fresh answer) or **Từ bộ nhớ đệm** (from the cache), time, searches, sources, and the **Request ID** (paste it into Grafana to see that request's logs);
- **Activities**: what the agent did (searches and their queries, or a direct reply to small talk).

The sidebar shows whether the API is up and how many chunks are indexed, and has **Ingest documents** and **New conversation** buttons.

```mermaid
flowchart LR
    B["Browser"] --> U["Streamlit server<br/>ui, port 8501"]
    U -->|"X-API-Key: UI_API_KEY<br/>X-Request-ID: ui-..."| A["API<br/>port 8000"]
```

The UI is a small server of its own: the browser only talks to Streamlit, and Streamlit calls the API with its own key. **The key stays on the server and never reaches the browser.** Give the UI its own client in `.env`:

```dotenv
API_KEYS=demo:<key1>,ui:<key2>
UI_API_KEY=<key2>
```

Because it is its own client, the UI has its own rate limit and shows up as `client=ui` in the logs. All browser users share that one client.

- Asking the same question again returns the saved answer in milliseconds, with its sources. See [Caching](#caching) for when that happens.
- Errors are shown as plain messages: a wrong key (401), too many requests with the wait time (429), or a timeout (504).

To run the UI without Docker, against the API on your machine:

```powershell
pip install -e ".[ui]"
$env:UI_API_KEY = "<key2>"; streamlit run ui/app.py
```

### Browse the vector index

A read-only page to inspect the local Chroma index (`CHROMA_PATH`): chunks per file, text filter, and each chunk's text, metadata and vector.

```powershell
uv run --extra ui streamlit run tools/chroma_browser.py --server.port 8502
```

It opens the files directly (Chroma runs embedded, there is no server), so it shows the index the CLI writes, not the Docker `chroma-data` volume. Press **Reload from disk** after an ingest.

## Rate limiting

Each client (the name before `:` in `API_KEYS`) can send at most `RATE_LIMIT_PER_MINUTE` requests per minute to `/api/chat` and `/api/ingest` together. One uncached chat keeps the local model busy for up to a minute, so one client must not be able to fill the queue for everyone.

```mermaid
flowchart TD
    A["Request<br/>POST /api/chat or /api/ingest"] --> B{"Valid X-API-Key?"}
    B -->|no| R1["401 Unauthorized<br/>not counted"]
    B -->|"yes: client = demo"| C["Count this request<br/>Redis INCR, one key per minute"]
    C <--> S[("Redis<br/>key expires after 60 s")]
    C --> D{"Count over<br/>RATE_LIMIT_PER_MINUTE?"}
    D -->|yes| R2["429 Too Many Requests<br/>Retry-After: seconds left"]
    D -->|no| E["Chat or ingest runs"]
```

It uses a **fixed window**: one counter per client per clock minute, which starts again at 0 when the minute changes.

```text
RATE_LIMIT_PER_MINUTE=3, client "demo"

10:41  ✓ ✓ ✓ ✗ ✗     4th and 5th request → 429, Retry-After = seconds until 10:42
10:42  ✓ ...         new minute, new counter
```

| Setting | Default | Meaning |
|---|---|---|
| `RATE_LIMIT_PER_MINUTE` | `0` | Requests per client per minute. `0` turns it off |

- **Where it counts:** in Redis when `REDIS_URL` is set (shared by all workers), in memory otherwise.
- **Redis down:** requests are allowed (fail open) and one WARNING is logged, so an outage never blocks chat.
- **Not limited:** `/health`, `/ready` and `/metrics`. A request with a bad key gets 401 before it is counted.
- **Visible in Grafana:** 429s are counted in `rag_http_requests_total{status="429"}`, and each one logs `Rate limit exceeded` with the client name (never the key).

Try it with `RATE_LIMIT_PER_MINUTE=3`. An empty message is rejected without calling the model, but still counts:

```powershell
$h = @{ "X-API-Key" = "<your key>" }
1..4 | ForEach-Object {
  try { Invoke-WebRequest -Method Post -Uri http://localhost:8000/api/chat -Headers $h -ContentType "application/json" -Body '{"message":""}' | Out-Null }
  catch { "$($_.Exception.Response.StatusCode.value__) Retry-After=$($_.Exception.Response.Headers['Retry-After'])" }
}
# 422, 422, 422, 429 Retry-After=37
```

## Monitoring

```powershell
docker compose --profile monitoring up -d --build
```

| Tool | URL | Role |
|---|---|---|
| Grafana | http://localhost:3000/d/rag-api/rag-api | Dashboard (view without login) |
| Prometheus | http://localhost:9090/targets | Scrapes `api:8000/metrics` every 15 s |
| Loki | via Grafana | Stores the API's JSON logs |
| Alloy | http://localhost:12345 | Ships container logs to Loki |

The dashboard shows chats, answer cache hit ratio, failures by reason, LLM calls per chat, requests per second, p95 latency per route and per step (`embed`, `dense`, `bm25`, `rerank`, `context`, `llm`), the average time per step (slowest first), and the API logs.

Grafana loads the dashboard from `monitoring/grafana/dashboards/` when it starts. After editing that file, run `docker compose restart grafana` to see the change.

Every log line is one JSON object with a `request_id`. Type a request ID in the `request_id` box to see only that request's lines:

![Logs filtered by one request ID](docs/images/grafana-request-id.png)

Logs hold IDs, counts, lengths and timings, never question or answer text, keys or headers. Metric labels have a small fixed set of values: unknown URLs are counted as `other`, and request IDs are never labels.

## CI

GitHub Actions runs on every push to `master` and every pull request. The [release workflow](#releases) runs the same CI before it publishes anything.

```mermaid
flowchart TD
    A["Push or pull request"] --> T["Lint and test<br/>ruff, pytest"]
    A --> D1["Docker build (api)"]
    A --> D2["Docker build (ui)"]
```

All three jobs run at the same time.

| Job | What it checks |
|---|---|
| **Lint and test** | Installs the project with `pip install -e ".[dev]"`, then runs `ruff check .` and `pytest` |
| **Docker build** | A matrix job: one job per image (`api`, `ui`), each running `docker build`. `fail-fast: false`, so one failing image doesn't cancel the other |

- **CPU-only torch:** CI installs torch from the PyTorch CPU index before the project. The default Linux build pulls several GB of CUDA libraries that CI doesn't need.
- **Not locked:** CI installs the newest versions `pyproject.toml` allows, not the exact versions in `uv.lock`. A new release of a dependency can make CI fail before it fails for you locally.
- **No caching:** every run downloads dependencies and builds the images from scratch, so a run takes a few minutes.

The Trivy scan of the images is a separate workflow, [`image-scan.yml`](.github/workflows/image-scan.yml). It runs every Monday, on every release, and by hand (**Actions → Image scan → Run workflow**). It looks for known vulnerabilities (CVEs) in the images and only **reports**: results are in the job log, showing CRITICAL and HIGH findings that have a fix. To make findings fail the workflow, change `exit-code` to `"1"`. To accept a finding, add its ID to a `.trivyignore` file with the reason.

The chat model does not run in CI (no GPU): tests use a fake LLM.

## Releases

Pushing a version tag (`v0.2.0`) runs `.github/workflows/release.yml`. It publishes the Docker images, creates a GitHub Release and deploys to AWS, but only if the code passes CI.

```mermaid
flowchart TD
    A["Push tag v0.2.0"] --> C["CI<br/>same lint, tests and Docker build"]
    A --> V["Version check<br/>tag matches pyproject.toml"]
    A --> S["Image scan<br/>Trivy, report only"]
    C --> P["Publish images<br/>api and ui to GHCR"]
    V --> P
    S --> P
    P --> R["GitHub Release<br/>notes from commits and PRs"]
```

| Job | What it does |
|---|---|
| **CI** | Reuses `ci.yml` (lint, tests, Docker build), so a release is tested the same way as a pull request |
| **Version check** | Fails if the tag (`v0.2.0`) does not match `version` in `pyproject.toml` (`0.2.0`) |
| **Image scan** | Reuses `image-scan.yml`: a Trivy scan of both images before they are published. It only reports, so it never blocks a release |
| **Publish images** | Builds the `api` and `ui` images and pushes them to GitHub Container Registry (GHCR) |
| **GitHub Release** | Creates the release with notes generated from merged PRs and commits |
| **Deploy** | Logs in to AWS with OIDC and tells the EC2 server to run the new images (see [Deploy to AWS](#deploy-to-aws)) |

### Make a release

Versions follow [SemVer](https://semver.org): `MAJOR.MINOR.PATCH`. Bump the version, commit, then push a tag:

```powershell
uv version 0.3.0
git add pyproject.toml uv.lock
git commit -m "chore: release v0.3.0"
git push
git tag -a v0.3.0 -m "v0.3.0"
git push origin v0.3.0
```

- **`uv version`** updates `pyproject.toml` and `uv.lock` together. If you edit `pyproject.toml` by hand, run `uv lock` too: `uv.lock` also stores the project version, and CI fails with `The lockfile at uv.lock needs to be updated`.
- **Pre-releases:** a tag with a dash (`v0.3.0-rc.1`) is marked as a pre-release.
- **No secrets to set up:** publishing uses the built-in `GITHUB_TOKEN`, and the deploy uses OIDC, so no AWS key is stored in GitHub. Only the jobs that publish get write access. The deploy needs three repository variables (see [Deploy to AWS](#deploy-to-aws)).
- **A release failed?** Nothing is published until CI and the version check pass. Fix the problem, then move the tag:

  ```powershell
  git push --delete origin v0.3.0
  git tag -d v0.3.0
  git tag -a v0.3.0 -m "v0.3.0"
  git push origin v0.3.0
  ```

  Only do this for a release that failed. Once images are published, never reuse a version: release `v0.3.1` instead.

### Docker images

Each release pushes two images, each with two tags:

| Image | Tags |
|---|---|
| `ghcr.io/khanhdoan-2809/local-agentic-rag-api` | `v0.3.0`, `latest` |
| `ghcr.io/khanhdoan-2809/local-agentic-rag-ui` | `v0.3.0`, `latest` |

```powershell
docker pull ghcr.io/khanhdoan-2809/local-agentic-rag-api:v0.3.0
```

- **Use the version tag to deploy, not `latest`.** A version tag always points to the same image, so you know what is running, and a rollback just means using the previous tag. `latest` moves with every release.
- **Visibility:** a new GHCR package can start out private. If `docker pull` says `denied`, open the package on GitHub (profile → **Packages**) → **Package settings** and change its visibility. This is needed once per image.
- The images do not include the Hugging Face models: they download on first start into the `hf-cache` volume.
- **API image layers:** the [Dockerfile](Dockerfile) installs CPU-only torch, then the other dependencies at the `uv.lock` versions, then copies the code last (found through `PYTHONPATH`, no `pip install -e .`). A code change rebuilds only the last layer. uv is mounted only while installing and `torch/test` is removed, so the compressed image is about 418 MB.

## Deploy to AWS

One EC2 server runs the same Docker stack as your machine (API, UI, Redis). Terraform creates the server, and every release tag deploys to it automatically.

> **Status:** the server, its Bedrock permission and the deploy pipeline are ready. The app still calls Ollama, which does not run on the server, so `/health` and ingest work there but chat does not yet. The Bedrock chat client comes next.

```mermaid
flowchart TD
    T["Release workflow<br/>Deploy job"] -->|"OIDC: short-lived AWS credentials"| R["IAM role<br/>rag-github-deploy"]
    R -->|"SSM send-command"| E["EC2 server<br/>docker compose pull + up -d"]
    E --> H["Health check<br/>GET /health"]
    E -.->|"instance role"| B["Amazon Bedrock"]
```

### What Terraform creates

All files are in `infra/`, one file per kind of resource:

| File | Creates |
|---|---|
| `ec2.tf` | The server: Amazon Linux 2023, `t3.large`, 30 GB disk, Docker + Compose installed at first boot |
| `iam.tf` | The server's role: call Bedrock (`bedrock:InvokeModel`) and accept SSM commands |
| `network.tf` | Security group: only your IP can reach the API (`8000`) and UI (`8501`). SSH is closed |
| `github_oidc.tf` | GitHub OIDC provider and the `rag-github-deploy` role. Only `v*` tags of this repo can use it, and only to send commands to this one server |
| `variables.tf`, `outputs.tf`, `versions.tf` | Inputs (`region`, `my_ip`, `instance_type`, `github_repo`), outputs and provider version |

- **No AWS keys anywhere:** the server uses its instance role, and GitHub Actions trades its OIDC token for credentials that last about an hour.
- **No SSH:** commands reach the server through AWS Systems Manager (SSM), so port 22 stays closed.
- `http_put_response_hop_limit = 2` lets the Docker containers use the server's role.

### 1. Create the AWS resources

Requirements: [Terraform](https://developer.hashicorp.com/terraform/install), the AWS CLI (`aws configure`) and the [Session Manager plugin](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html). In the Bedrock console, enable access to the model you want to use.

Create `infra/terraform.tfvars` (git-ignored) with your public IP:

```hcl
my_ip = "1.2.3.4/32"
```

Then:

```powershell
cd infra
terraform init
terraform plan     # review what will be created
terraform apply
terraform output   # instance_id, public_ip, deploy_role_arn
```

The Terraform state stays on your machine (`infra/*.tfstate`, git-ignored). Do not delete it: Terraform needs it to change or destroy the resources.

### 2. Set up the server once

Secrets go straight onto the server: never into git, Terraform or GitHub.

```powershell
aws ssm start-session --target <instance_id>
```

```bash
sudo tee /opt/rag/.env > /dev/null <<'EOF'
API_KEYS=demo:<key1>,ui:<key2>
UI_API_KEY=<key2>
RATE_LIMIT_PER_MINUTE=10
EOF
sudo mkdir -p /opt/rag/documents
sudo curl -fsSL -o /opt/rag/documents/sample_loan_policy.md \
  https://raw.githubusercontent.com/khanhdoan-2809/local-agentic-rag/master/data/documents/sample_loan_policy.md
```

Make both GHCR packages public (see [Docker images](#docker-images)), or the server cannot pull them.

### 3. Connect GitHub to AWS

In GitHub: **Settings → Secrets and variables → Actions → Variables**, add:

| Variable | Value |
|---|---|
| `AWS_DEPLOY_ROLE_ARN` | `terraform output deploy_role_arn` |
| `AWS_REGION` | `us-east-1` |
| `EC2_INSTANCE_ID` | `terraform output instance_id` |

These are variables, not secrets: none of them gives access on its own.

### 4. Deploy

[Make a release](#make-a-release). After the images are published, the **Deploy** job:

1. logs in to AWS with OIDC,
2. sends one SSM command to the server: download `deploy/compose.prod.yml` at that tag, `docker compose pull`, `docker compose up -d`,
3. waits for `GET /health` to answer (up to 10 minutes; the first pull is slow).

`deploy/compose.prod.yml` is the production version of `docker-compose.yml`: it uses the published images (`IMAGE_TAG`) instead of building, and Redis is not exposed. Chroma, the Hugging Face models and Redis live in Docker volumes, so a deploy replaces the containers but keeps the data.

After the first deploy, index the documents once:

```powershell
Invoke-RestMethod -Method Post -Uri http://<public_ip>:8000/api/ingest -Headers @{ "X-API-Key" = "<key1>" } -ContentType "application/json" -Body '{}'
```

Open `http://<public_ip>:8501` for the UI and `http://<public_ip>:8000/health` for the API.

- **Rollback:** open the previous tag's **Release** run in GitHub Actions and re-run its `deploy` job. It deploys that older tag again.
- **Test by hand:** in an SSM session, run the same steps with a tag that already exists:

  ```bash
  cd /opt/rag
  sudo curl -fsSL -o compose.yml https://raw.githubusercontent.com/khanhdoan-2809/local-agentic-rag/<branch-or-tag>/deploy/compose.prod.yml
  sudo IMAGE_TAG=v0.2.0 docker compose up -d
  ```

### Troubleshooting

| Symptom | Cause |
|---|---|
| `Not authorized to perform sts:AssumeRoleWithWebIdentity` | The run is not from a `v*` tag, or the job lost `id-token: write` |
| `EntityAlreadyExists` on `terraform apply` | Your account already has the GitHub OIDC provider: use a `data` source for it instead of creating it |
| `start-session`: target not connected | The server is still booting (wait ~2 minutes) |
| `denied` on `docker compose pull` | A GHCR package is still private |
| `curl ... 404` for the compose file | `deploy/compose.prod.yml` is not committed at that tag |
| Cannot open port 8000 or 8501 | Your IP changed: update `terraform.tfvars` and run `terraform apply` |

### Cost

`t3.large` costs roughly $60 per month if it runs all the time, plus the disk and Bedrock tokens. To remove everything:

```powershell
cd infra
terraform destroy
```

## Project structure

```text
src/rag_assistant/
├── api.py          # FastAPI endpoints
├── cli.py          # local-rag commands
├── application.py  # Builds and wires every component once
├── config.py       # Settings from .env
├── models.py       # Shared data types (chunks, sources, results)
├── evaluation.py   # Retrieval eval (Hit@K, MRR)
├── ingestion/      # Load files, chunk, embed, store
├── retrieval/      # Embeddings, ChromaDB, BM25, rerank, hybrid search
├── agent/          # Agent loop, tool calling, Ollama client, chat memory, small talk
├── cache/          # Redis / in-memory caching
├── observability/  # Request IDs, JSON logs, timings, deadline, metrics
└── security/       # API key auth, rate limiting
ui/                 # Streamlit chat page (own Dockerfile)
tools/              # Dev tools: chroma_browser.py (read-only index browser)
data/
├── documents/      # Your files
├── evaluation/     # Test questions for `local-rag eval`
└── chroma/         # Local vector database
monitoring/         # Prometheus, Loki, Alloy and Grafana configs + dashboard
infra/              # Terraform: EC2 server, IAM roles, security group, GitHub OIDC
deploy/             # compose.prod.yml: the stack the server runs
docs/images/        # Screenshots for this README
```

## Good to know

- Models download once (when the API first starts, or on the first CLI command that needs them), then run locally.
- If you change the embedding model, use a new `CHROMA_COLLECTION` and re-ingest.
- BM25 index and chat history are in memory and reset on restart.
- `local-rag eval` measures retrieval (Hit@K, MRR), not answer correctness.
- The sample loan and API documents are fictional.
- CI (GitHub Actions) runs lint, tests, Docker builds and Trivy scans: see [CI](#ci).
- A version tag publishes Docker images to GHCR and creates a GitHub Release: see [Releases](#releases).
- The same tag deploys to one EC2 server created with Terraform: see [Deploy to AWS](#deploy-to-aws).
