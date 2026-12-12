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
- Embeddings and answers are cached, so repeated work is fast (see [Chat UI](#chat-ui) for when a repeated question is a cache hit).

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

Redis is optional. Without `REDIS_URL`, caches live in memory.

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

Long chats get slower, because earlier answers are sent to the LLM too. In one test, the 5th question in the same chat hit `LLM_TIMEOUT_SECONDS` (120 s) and the API returned 504; the same question in a new chat took 53 s.

- **Memory:** a loaded `qwen2.5:7b` uses about 5 GB of RAM. To free it when idle, set `LLM_KEEP_ALIVE=30m` (unload after 30 idle minutes).
- **Logs:** `Chat completed` has `small_talk: true` for fixed replies, and `timings_ms.llm` shows how long the LLM took. `Warm-up finished` shows how long each model took to load.
- **Assistant name:** the assistant calls itself "Trợ lý tài liệu" ("Document Assistant"). To rename it, change `ASSISTANT_NAME_VI` and `ASSISTANT_NAME_EN` in `small_talk.py`; the system prompt uses them too.
- **Windows without Docker:** use `http://127.0.0.1:11434/v1` for `OLLAMA_BASE_URL`. `localhost` can add up to about 2 s per new connection on Windows.

## Chat UI

Open `http://localhost:8501` to chat with your documents in the browser.

![Streamlit chat UI with an answer, numbered citations and sources](docs/images/streamlit-ui.jpg)

Each answer shows:
- the answer, with citations numbered `[1]`, `[2]`... that match the **Sources** list;
- a status line: **Fresh answer** or **Cache hit**, time, searches, sources, and the **Request ID** (paste it into Grafana to see that request's logs);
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

- Asking the same question again (same wording; case and spaces don't matter) returns the saved answer in milliseconds, with its sources:
  - **in the same chat**, always;
  - **in another chat**, if it was first asked before any other document question in its chat (small talk like "hi" doesn't count). An answer given later in a chat may depend on the earlier turns ("còn quỹ tín dụng thì sao?"), so it is kept for that chat only.
- Saved answers last 7 days (`ANSWER_CACHE_TTL_SECONDS`). Re-ingesting documents, or changing the model or the system prompt, starts fresh, because those are part of the cache key. "Not found" and other fixed replies are never saved.
- The `Chat completed` log has `cache_status`: `hit` (shared), `chat_hit` (same chat), `miss`, `chat_miss` (only this chat's cache was checked), `off` or `not_checked` (small talk, empty index).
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

The dashboard shows chats, answer cache hit ratio, failures by reason, LLM calls per chat, requests per second, p95 latency per route and per step (`llm`, `embed`, `dense`, `bm25`, `rerank`), and the API logs.

Every log line is one JSON object with a `request_id`. Type a request ID in the `request_id` box to see only that request's lines:

![Logs filtered by one request ID](docs/images/grafana-request-id.png)

Logs hold IDs, counts, lengths and timings, never question or answer text, keys or headers. Metric labels have a small fixed set of values: unknown URLs are counted as `other`, and request IDs are never labels.

## CI

GitHub Actions runs on every push to `master` and every pull request. The [release workflow](#releases) runs the same CI before it publishes anything.

```mermaid
flowchart TD
    A["Push or pull request"] --> L["Lint<br/>ruff, compose config, Trivy repo scan"]
    A --> T["Tests<br/>pytest with locked dependencies"]
    L --> D["Docker build<br/>api and ui images, in parallel"]
    T --> D
    D --> S["Trivy image scan<br/>each image"]
```

| Job | What it checks |
|---|---|
| **Lint** | `ruff`, `docker compose config` (all profiles), and a Trivy scan of the repo |
| **Tests** | `pytest` with the exact versions from `uv.lock` |
| **Docker build** | Builds the `api` and `ui` images, then a Trivy scan of each one |

- **Locked versions:** CI installs from `uv.lock`, so it tests the same versions you run. The one exception is torch: the lock has the CUDA build for Linux (several GB), so CI installs the same torch version, CPU-only.
- **Trivy** looks for known vulnerabilities (CVEs) in dependencies and images, committed secrets, and risky Dockerfile settings. It only **reports**: results are in the job log, showing CRITICAL and HIGH findings that have a fix. It does not fail CI yet (`exit-code: "0"`). To make findings fail CI, change it to `"1"`. To accept a finding, add its ID to a `.trivyignore` file with the reason.
- **Fast reruns:** uv downloads and Docker layers are cached between runs.
- **Pinned actions:** actions without a major version tag (`setup-uv`, `trivy-action`) are pinned to a commit SHA.

The chat model does not run in CI (no GPU): tests use a fake LLM.

## Releases

Pushing a version tag (`v0.2.0`) runs `.github/workflows/release.yml`. It publishes the Docker images and creates a GitHub Release, but only if the code passes CI.

```mermaid
flowchart TD
    A["Push tag v0.2.0"] --> C["CI<br/>same lint, tests and Docker build"]
    A --> V["Version check<br/>tag matches pyproject.toml"]
    C --> P["Publish images<br/>api and ui to GHCR"]
    V --> P
    P --> R["GitHub Release<br/>notes from commits and PRs"]
```

| Job | What it does |
|---|---|
| **CI** | Reuses `ci.yml` (lint, tests, Docker build), so a release is tested the same way as a pull request |
| **Version check** | Fails if the tag (`v0.2.0`) does not match `version` in `pyproject.toml` (`0.2.0`) |
| **Publish images** | Builds the `api` and `ui` images and pushes them to GitHub Container Registry (GHCR) |
| **GitHub Release** | Creates the release with notes generated from merged PRs and commits |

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
- **No secrets to set up:** the workflow uses the built-in `GITHUB_TOKEN`. Only the jobs that publish get write access.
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
