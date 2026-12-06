# Local Agentic RAG

Ask questions about your own PDF, DOCX, TXT, and Markdown files, fully on your machine.

- **Chat model:** Ollama + Qwen 2.5 7B
- **Embeddings & reranker:** Sentence Transformers
- **Vector database:** ChromaDB
- **Cache:** Redis (or in-memory)
- **API:** FastAPI
- **Monitoring:** Prometheus, Loki, Alloy and Grafana

![Grafana dashboard for the RAG API](docs/images/grafana-dashboard.png)

## How it works

**1. Ingest documents**

```mermaid
flowchart TD
    A["Documents<br/>PDF / DOCX / TXT / MD"] --> B["Load + Chunk"]
    B --> C["Embed<br/>all-MiniLM-L6-v2"]
    C --> D[("ChromaDB")]
    D --> E["BM25 keyword index"]
```

**2. Answer a question**

```mermaid
flowchart TD
    A["Question"] --> B["Agent<br/>Qwen 2.5"]
    B -->|needs documents| C["Hybrid search<br/>Dense + BM25 → RRF"]
    C --> D["Rerank<br/>Cross-encoder"]
    D --> B
    B --> E["Answer + cited sources"]
```

- The agent decides if it needs to search, and can search up to 3 times.
- Hybrid search finds passages by meaning (dense) and by exact words (BM25).
- The reranker puts the best passages first.
- Embeddings and answers are cached, so repeated work is fast.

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
| `GET /ready` | No | Checks vector store and Ollama model |
| `GET /metrics` | No | Prometheus metrics (counts and timings only) |
| `POST /api/ingest` | Yes | Index files in `data/documents` |
| `POST /api/chat` | Yes | Ask a question |

Send the key in the `X-API-Key` header. Send an optional `X-Request-ID` header to follow a request through the logs; the API returns it in the response. A chat that runs longer than `REQUEST_TIMEOUT_SECONDS` (default 180) returns 504. Too many requests from one client return 429 (see [Rate limiting](#rate-limiting)).

## Run with Docker

```powershell
docker compose up --build
```

This starts the API and Redis. Ollama runs on your host by default; to run it in Docker too, add `--profile ollama`.

The Chroma database in Docker starts empty, so index the sample documents once:

```powershell
Invoke-RestMethod -Method Post -Uri http://localhost:8000/api/ingest -Headers @{ "X-API-Key" = "<your key>" } -ContentType "application/json" -Body '{}'
```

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

## Project structure

```text
src/rag_assistant/
├── agent.py        # Agent loop and tool calling
├── api.py          # FastAPI endpoints
├── cli.py          # local-rag commands
├── config.py       # Settings from .env
├── ingestion.py    # Load, chunk, embed, store
├── retrieval.py    # Hybrid search + rerank
├── cache/          # Redis / in-memory caching
├── observability/  # Request IDs, JSON logs, timings, deadline, metrics
└── security/       # API key auth, rate limiting
data/
├── documents/      # Your files
├── evaluation/     # Test questions for `local-rag eval`
└── chroma/         # Local vector database
monitoring/         # Prometheus, Loki, Alloy and Grafana configs + dashboard
docs/images/        # Screenshots for this README
```

## Good to know

- Models download on first use, then run locally.
- If you change the embedding model, use a new `CHROMA_COLLECTION` and re-ingest.
- BM25 index and chat history are in memory and reset on restart.
- `local-rag eval` measures retrieval (Hit@K, MRR), not answer correctness.
- The sample loan and API documents are fictional.
- CI (GitHub Actions) runs ruff, pytest, and a Docker build.
