# Local Agentic RAG

A simple, local-first RAG application for asking questions about your own PDF, DOCX, TXT, and Markdown files. It uses **Ollama + Qwen 2.5** for chat, **Sentence Transformers** for embeddings and reranking, and **ChromaDB** for vector storage.

## Workflow

The project has two main workflows: indexing documents and answering questions.

### 1. Document ingestion

This workflow runs when you add or update files in `data/documents/`.

```mermaid
flowchart TD
    A["Documents<br/>PDF / DOCX / TXT / MD"] --> B["Document Loader<br/>Extract text and metadata"]
    B --> C["Chunking<br/>Split into overlapping passages"]
    C --> D["Embedding Model<br/>all-MiniLM-L6-v2"]
    D --> E[("ChromaDB<br/>Store chunks and vectors")]
    E --> F["Refresh Retriever"]
    F --> G["Build BM25 Index<br/>In memory"]
```

- **Load:** Extract text and keep source information, such as file name and PDF page.
- **Chunk:** Split long documents into smaller passages with overlap.
- **Embed:** Convert each passage into a vector.
- **Store:** Save passages, vectors, and metadata in local ChromaDB.
- **Index:** Build the BM25 keyword index from the stored passages.

### 2. Question answering

When a user asks a question, the agent decides whether it needs information from the local documents. Document questions use the retrieval workflow below.

```mermaid
flowchart TD
    A["User Question"] --> B["Ollama Agent<br/>Qwen 2.5"]
    B --> C{"Need document evidence?"}
    C -->|No| H["Generate Direct Answer"]
    C -->|Yes| D["Call search_documents Tool"]
    D --> E["Dense Search<br/>ChromaDB"]
    D --> F["Keyword Search<br/>BM25"]
    E --> G["Reciprocal Rank Fusion<br/>Combine rankings"]
    F --> G
    G --> I["Cross-Encoder Reranker<br/>Reorder candidates"]
    I --> J["Top Relevant Chunks"]
    J --> K["Return Evidence to Agent"]
    K --> L{"Need another search?"}
    L -->|Yes, within tool limit| D
    L -->|No| M["Generate Grounded Answer"]
    M --> N["Validate Chunk Citations"]
    H --> N
    N --> O["Answer + Sources"]
```

- **Dense search:** Finds passages with similar meaning.
- **BM25:** Finds passages containing matching keywords.
- **RRF:** Combines the dense and keyword result rankings.
- **Reranker:** Scores the question and each passage together to improve ordering.
- **Agent:** Can make up to three focused retrieval tool calls (configurable).
- **Answer:** Uses retrieved evidence, includes chunk citations, and should say when evidence is insufficient.

### 3. Overall architecture

This diagram shows how the main parts connect.

```mermaid
flowchart TB
    subgraph INGEST["Document Ingestion"]
        A["Local Documents"] --> B["Loader and Chunker"]
        B --> C["Local Embeddings"]
        C --> D[("ChromaDB")]
        D --> E["BM25 Index"]
    end

    subgraph SEARCH["Hybrid Retrieval"]
        F["User Query"] --> G["Query Embedding"]
        G --> H["Dense Search"]
        F --> I["BM25 Search"]
        H --> J["RRF"]
        I --> J
        J --> K["Cross-Encoder Reranker"]
        K --> L["Top Evidence Chunks"]
    end

    subgraph ANSWER["Agent and Answer"]
        M["Ollama / Qwen Agent"] --> N["search_documents Tool"]
        N --> F
        L --> M
        M --> O["Grounded Answer"]
        O --> P["Citation Validation"]
    end

    D -.-> H
    E -.-> I
```

## Main components

| Component | Technology | Purpose |
|---|---|---|
| Chat model | Ollama + Qwen 2.5 7B | Agent and answer generation |
| Embeddings | `all-MiniLM-L6-v2` | Convert text into vectors |
| Vector database | ChromaDB | Store and search vectors |
| Keyword search | BM25 | Match exact terms |
| Ranking fusion | RRF | Combine dense and keyword rankings |
| Reranker | Cross-encoder | Improve result ordering |
| API | FastAPI | Expose chat and ingestion endpoints |

## Project structure

```text
local-agentic-rag/
├── data/
│   ├── documents/          # Add your documents here
│   ├── evaluation/         # Retrieval test questions
│   └── chroma/             # Local vector database
├── src/rag_assistant/
│   ├── agent.py            # Agent loop and tool calling
│   ├── api.py              # FastAPI endpoints
│   ├── application.py      # Component wiring
│   ├── bm25.py             # Keyword search
│   ├── chunking.py         # Text splitting
│   ├── cli.py              # CLI commands
│   ├── config.py           # Configuration
│   ├── embeddings.py       # Embedding model
│   ├── evaluation.py       # Hit@K and MRR
│   ├── ingestion.py        # Document ingestion
│   ├── llm.py              # Ollama client and session memory
│   ├── loaders.py          # File readers
│   ├── models.py           # Data models
│   ├── reranking.py        # Cross-encoder
│   ├── retrieval.py        # Hybrid retrieval
│   └── store.py            # ChromaDB storage
├── tests/                  # Unit tests
├── .env.example
├── pyproject.toml
└── requirements.txt
```

## Setup

Requirements: **Python 3.11+** and **Ollama**.

```powershell
# Download the chat model
ollama pull qwen2.5:7b

# Create and activate a virtual environment
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1

# Install dependencies
python -m pip install --upgrade pip
pip install -e ".[dev]"

# Create local configuration
Copy-Item .env.example .env
```

Put your files in `data/documents/`. Adjust model names and retrieval settings in `.env` if needed.

## Run

```powershell
# Index documents
local-rag ingest

# Ask a question
local-rag ask "What documents are required for a loan application?"

# Evaluate retrieval
local-rag eval

# Run tests
pytest

# Start the API
uvicorn rag_assistant.api:app --reload --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000/docs` for interactive API documentation.

API endpoints: `GET /health`, `POST /api/ingest`, and `POST /api/chat`.

## Evaluation

`local-rag eval` compares retrieved source files with expected source files in `data/evaluation/questions.json`.

- **Hit@K:** Did at least one expected source appear in the top K results?
- **MRR:** How high was the first expected source ranked?

These metrics measure retrieval quality, not the correctness of the generated answer.

## Notes and limitations

- Embedding and reranker models download on first use if they are not cached; inference then runs locally.
- Keep the same embedding model and dimension for an existing Chroma collection. Use a new collection and re-index when changing models.
- BM25 and conversation history are in memory and reset when the app restarts.
- Citation checks confirm that chunk IDs were retrieved; they do not prove every answer claim is correct.
- The included loan and API documents are fictional examples for testing.
