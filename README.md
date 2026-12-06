# Local Agentic RAG

Ask questions about your own PDF, DOCX, TXT, and Markdown files, fully on your machine.

- **Chat model:** Ollama + Qwen 2.5 7B
- **Embeddings & reranker:** Sentence Transformers
- **Vector database:** ChromaDB
- **Cache:** Redis (or in-memory)
- **API:** FastAPI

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
| `POST /api/ingest` | Yes | Index files in `data/documents` |
| `POST /api/chat` | Yes | Ask a question |

Send the key in the `X-API-Key` header.

## Run with Docker

```powershell
docker compose up --build
```

This starts the API and Redis. Ollama runs on your host by default; to run it in Docker too, add `--profile ollama`.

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
└── security/       # API key auth
data/
├── documents/      # Your files
├── evaluation/     # Test questions for `local-rag eval`
└── chroma/         # Local vector database
```

## Good to know

- Models download on first use, then run locally.
- If you change the embedding model, use a new `CHROMA_COLLECTION` and re-ingest.
- BM25 index and chat history are in memory and reset on restart.
- `local-rag eval` measures retrieval (Hit@K, MRR), not answer correctness.
- The sample loan and API documents are fictional.
- CI (GitHub Actions) runs ruff, pytest, and a Docker build.
