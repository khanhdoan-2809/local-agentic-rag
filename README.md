# Local Agentic RAG

[![CI](https://github.com/khanhdoan-2809/local-agentic-rag/actions/workflows/ci.yml/badge.svg)](https://github.com/khanhdoan-2809/local-agentic-rag/actions/workflows/ci.yml)

Ask questions about your own PDF, DOCX, TXT, and Markdown files, fully on your machine.

- **Chat model:** Ollama + Qwen 2.5 7B
- **Embeddings & reranker:** Sentence Transformers
- **Vector database:** ChromaDB
- **Cache:** Redis
- **API:** FastAPI
- **Chat page:** React
- **Admin portal:** React, for user accounts, the audit log and usage
- **Monitoring:** Prometheus, Loki, Alloy and Grafana

<table>
  <tr>
    <td rowspan="2" width="50%" valign="top"><a href="#chat-page">Chat</a>: answers from your documents, with their sources<br><img src="docs/images/chat-ui.png" alt="Chat page: a question, its answer with numbered citations, and the list of sources"></td>
    <td><a href="#admin-portal">Admin portal</a>: accounts and logins<br><img src="docs/images/portal-users.png" alt="Admin portal: the list of users with their role, status and last login"></td>
  </tr>
  <tr>
    <td>Usage per day, for everyone or one user<br><img src="docs/images/portal-usage.png" alt="Admin portal: totals and a bar chart of the chats per day"></td>
  </tr>
</table>

There is a Grafana dashboard too: see [Monitoring](#monitoring).

## How it works

**1. Ingest documents**

```mermaid
flowchart TD
    A["Documents<br/>PDF / DOCX / TXT / MD"] --> B["Load + Normalize + Chunk"]
    B --> C["Embed<br/>BAAI/bge-m3 (multilingual)"]
    C --> D[("ChromaDB")]
    D --> E["BM25 keyword index"]
```

Normalizing (`ingestion/normalize.py`) cleans the text before it is chunked:

- Unicode NFC, and no invisible characters (byte order mark, zero-width space, soft hyphen). Questions become NFC too.
- PDF headers in the first two lines of most pages, and page numbers, are removed.
- A document number split across two lines is joined: `TT-` + `NHNN` → `TT-NHNN`.

Case and accents are kept. Changing these rules changes the chunk IDs, so the next ingest embeds the affected files again. Not handled: footers other than page numbers, and footnotes mixed into the text.

Chunking (`CHUNK_BY`) splits a law by article (**Điều**), across page breaks. An article over `CHUNK_WORDS` is split between clauses (**khoản**), and every chunk starts with its article's name. Files without articles are split by `CHUNK_WORDS`, and by Markdown heading. `CHUNK_BY=words` uses that for every file. A chunk's page is the page it starts on.

Each chunk's ID is a hash (`_stable_id` in `ingestion/chunking.py`): SHA-256 of `source|page|chunk_index|text`, cut to 24 characters. The same input always gives the same ID. Before embedding a file, ingest compares its new IDs with the ones in ChromaDB:

```mermaid
flowchart TD
    A["Load, normalize, chunk the file"] --> B["Hash each chunk into an ID"]
    B --> C{"Same set of IDs<br/>as in ChromaDB?"}
    C -->|yes| D["Skip the file<br/>counted as unchanged"]
    C -->|no| E["Embed, upsert the chunks,<br/>delete the file's old ones"]
```

| Change | Result on the next ingest |
|---|---|
| Nothing | The file is skipped |
| Text edited | The file is indexed again. Chunks whose text did not change can reuse their vector from the [embedding cache](#caching) |
| File renamed | Every ID changes, because the file name is in the hash. The old name's chunks are removed when its folder is ingested |
| `CHUNK_WORDS`, `CHUNK_OVERLAP_WORDS` or `CHUNK_BY` changed | Files that now split differently are indexed again |

There is no hash of the whole file. So an unchanged file is still read and chunked on every ingest (only embedding is skipped), and the same file saved under two names is indexed twice.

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
- The model can also stop and ask you one question, when the answer depends on something only you know. This is off by default: see [Questions back to the user](#questions-back-to-the-user).
- With no documents ingested, the reply says so and asks you to click **Nạp tài liệu**, without calling the LLM.
- Hybrid search finds passages by meaning (dense) and by exact words (BM25).
- The reranker puts the best passages first.
- Embeddings and answers are cached, so repeated work is fast (see [Caching](#caching)).

## Quick start

Requirements: **[uv](https://docs.astral.sh/uv/)** and **Ollama**. The Python version is pinned in `.python-version` (3.11, the same as CI and Docker); uv downloads it if needed.

```powershell
ollama pull qwen2.5:7b

uv sync --extra dev          # .venv with the exact versions in uv.lock
.\.venv\Scripts\Activate.ps1

Copy-Item .env.example .env
```

The API needs Redis: it stops at once without `REDIS_URL`. `.env.example` sets it, so just start Redis:

```powershell
docker compose up -d redis
```

The API also needs a login, so it needs two more settings in `.env`:

- **`JWT_SECRET`** signs the login tokens (at least 32 bytes):

  ```powershell
  python -c "import secrets; print(secrets.token_urlsafe(48))"
  ```

- **`DATABASE_URL`** is where the accounts are. Docker Compose sets it for you. To run the API without Docker, start PostgreSQL with `docker compose up -d postgres` and use `postgresql://rag_chat:dev-chat@127.0.0.1:5432/rag`.

You add the tables and the first admin by hand: see [User accounts database](#user-accounts-database). That admin adds everyone else in the [admin portal](#admin-portal).

Put your files in `data/documents/`. Then start the [API](#run-the-api) and the [chat page](#chat-page), log in as an admin and click **Nạp tài liệu** to index them. Indexing and asking questions work only through the web.

For development:

```powershell
ruff check .                                       # lint
pyright                                            # type-check
pytest                                             # run tests
python tools/evaluate.py                           # check retrieval quality (ingest first)
python tools/evaluate.py --compare data/evaluation/baseline.json   # what changed since the baseline
python tools/evaluate_answers.py --compare data/evaluation/answer-baseline.json   # the answers too: 30 minutes or more on a CPU
```

`tests/test_redis_integration.py` runs against a real Redis on `127.0.0.1:6379` (database 15, its own keys only). Without one, those tests are skipped; the others use stand-ins from `tests/fakes.py`. `tests/test_database_integration.py` works the same way with PostgreSQL: `docker compose up -d postgres`. Part of `tests/test_deploy.py` runs only on Linux. The [two pages](#work-on-the-pages) have their own tests.

CI runs all the tests on every pull request, with nothing skipped, but not `tools/evaluate.py` or `tools/evaluate_answers.py`: see [CI](#ci).

## Run the API

```powershell
uvicorn rag_assistant.api:app --reload --port 8000
```

Open `http://127.0.0.1:8000/docs`.

| Endpoint | Auth | Purpose |
|---|---|---|
| `GET /health` | No | `{"status": "ok"}` while the process answers. It checks nothing else |
| `GET /ready` | No | Checks vector store (at least one chunk), the chat model (Ollama: model pulled; Bedrock: AWS credentials found, no Bedrock call), model warm-up and the accounts database. It names what is wrong; the reason is only in the logs |
| `GET /api/v1/status` | Yes | The number of indexed chunks, and the names of the chat and embedding models |
| `GET /metrics` | No | Prometheus metrics: counts, timings and the ingest queue's state. No IDs, paths or text (see [Monitoring](#monitoring)) |
| `POST /api/v1/ingest` | Admin | Queue indexing of files in `data/documents`. Answers **202** at once with a job (the same job again if an identical request is still waiting). **503** + `Retry-After` when the queue is full. See [Background jobs](#background-jobs) |
| `GET /api/v1/jobs/{job_id}` | Yes | A job's status: `queued`, `running`, `done` (with `result`) or `failed` (with `error`). Not rate-limited |
| `GET /api/v1/failed-jobs` | Admin | Every admin's failed ingest jobs, newest first (at most 50). Not rate-limited. See [Failed jobs](#failed-jobs-dead-letter-list) |
| `POST /api/v1/failed-jobs/{job_id}/retry` | Admin | Queue a new job for the same path. Answers **202** with the new job, like ingest. **404** when the job is not on the list, **503** when the queue is full |
| `POST /api/v1/chat` | Yes | Ask a question |
| `GET /api/v1/conversations` | Yes | Your recent chats, newest first (at most 50). **503** + `Retry-After` when Redis is down. Not rate-limited. See [Old conversations](#old-conversations) |
| `GET /api/v1/conversations/{session_id}` | Yes | The questions and answers of one of your chats, with their sources. **404** when it has expired or isn't yours. Not rate-limited |
| `DELETE /api/v1/conversations/{session_id}` | Yes | Delete one of your chats, for good. **204**, or **404** like above. Not rate-limited |
| `POST /api/v1/auth/login` | No | Email and password for a 15-minute access token and a refresh token. Needs the [accounts database](#user-accounts-database) |
| `POST /api/v1/auth/refresh` | No | A refresh token for a new pair of tokens. See [Stay logged in](#stay-logged-in) |
| `POST /api/v1/auth/logout` | Yes | Ends that login |
| `POST /api/v1/auth/browser/login`, `/refresh`, `/logout` | No | The same for the [chat page](#chat-page): the refresh token is in a cookie that page scripts can't read. **403** unless the `Origin` header is exactly `CHAT_ORIGIN` |
| `POST /api/v1/auth/logout-all` | Yes | Ends all of your logins: other devices and the admin portal too |
| `POST /api/v1/auth/password-reset` | No | A one-time code from an admin, for a new password |
| `GET /api/v1/users/me` | Yes | Your own email, name and role |
| `POST /api/v1/users/me/password` | Yes | Change your own password. It ends your other logins. For role `user` only: admins change theirs in the [portal](#admin-portal) |

Routes marked **Yes** need an access token in the `Authorization: Bearer <token>` header (see [Log in](#log-in)). Without a valid one they answer 401. **Admin** means that other users get 403. Send an optional `X-Request-ID` header to follow a request through the logs; the API returns it in the response. A chat that runs longer than `REQUEST_TIMEOUT_SECONDS` (default 180) returns 504. Too many requests from one user, or too many logins from one address, return 429 (see [Rate limiting](#rate-limiting)).

When it starts, the API loads its models in the background, and `/ready` returns 503 until they are loaded. See [Response time](#response-time).

### Log in

```powershell
$c = Get-Credential -Message "Email and password"
$body = @{ email = $c.UserName; password = $c.GetNetworkCredential().Password } | ConvertTo-Json
$login = Invoke-RestMethod -Method Post -Uri http://localhost:8000/api/v1/auth/login -ContentType "application/json; charset=utf-8" -Body $body
$h = @{ Authorization = "Bearer $($login.access_token)" }
```

The other examples use this `$h`. An access token lasts 15 minutes. The API checks the user in the database on every request, so logging out, disabling a user or changing their role counts at once. `AUTH_CACHE_TTL_SECONDS` changes that: see [Where the caches live](#where-the-caches-live).

### Stay logged in

Trade the refresh token for a new pair, without the password:

```powershell
$body = @{ refresh_token = $login.refresh_token } | ConvertTo-Json
$login = Invoke-RestMethod -Method Post -Uri http://localhost:8000/api/v1/auth/refresh -ContentType "application/json" -Body $body
$h = @{ Authorization = "Bearer $($login.access_token)" }
```

- **Each refresh token works once.** Always keep the newest one. Using an old one again ends the login, because it means that somebody may have copied it. The log then says `Refresh token used twice: login ended`.
- **Never send two refreshes at once with the same token**, for the same reason.
- A login ends after 7 days without a refresh, and always after 30 days.

`local-rag-admin auth cleanup` deletes logins that expired more than a day ago, and one-time codes that no longer work. It only saves space. Run it with `rag_admin` in `DATABASE_URL`: `rag_chat` may not delete logins.

### Passwords and the login lock

- **A password has 15 to 128 characters.** There are no rules about digits or symbols, and it can't be your email address.
- **An admin never sets a password.** The portal gives them a one-time code, which they pass on. The user opens **Bạn có mã đặt mật khẩu?** on the chat page (an admin: **Set password** in the portal) and chooses a password. A new account's code works for `SETUP_TOKEN_HOURS`, a reset code for 30 minutes.
- **After 5 wrong passwords the account is locked for 15 minutes**, even for the right password. Chat and the portal count separately, so nobody can lock an admin out of the portal by failing in chat. A password reset ends the lock.
- **The answer to a failed login never says why:** an unknown email, a wrong password, a locked and a disabled account all get the same 401, after the same time. The log line `Login refused` has the user's ID and `locked`.

### Old conversations

The [chat page](#chat-page) shows them in its sidebar. By script:

```powershell
Invoke-RestMethod -Uri http://localhost:8000/api/v1/conversations -Headers $h | ConvertTo-Json
```

```json
{
  "conversations": [
    { "session_id": "demo-2", "last_question": "hello", "updated_at": 1798248613.646607 },
    { "session_id": "demo-1", "last_question": "hi", "updated_at": 1798248613.5315151 }
  ]
}
```

- **`session_id`:** send it to `POST /api/v1/chat` to continue that chat.
- **`last_question`:** the first 100 characters of the last question.
- **`updated_at`:** when the chat was last used, in Unix time (seconds).

Read one of them:

```powershell
Invoke-RestMethod -Uri http://localhost:8000/api/v1/conversations/demo-1 -Headers $h | ConvertTo-Json -Depth 5
```

```json
{
  "session_id": "demo-1",
  "awaiting_reply": false,
  "turns": [
    {
      "question": "Điều kiện vay vốn là gì?",
      "answer": "... [[3f2a9c0b7d1e4a5f6b8c9d0e]]",
      "sources": [
        { "chunk_id": "3f2a9c0b7d1e4a5f6b8c9d0e", "source": "thong-tu-39-2016-cho-vay-hop-nhat-2026.pdf", "page": 8, "score": 3.964 }
      ]
    }
  ]
}
```

Delete it:

```powershell
Invoke-RestMethod -Method Delete -Uri http://localhost:8000/api/v1/conversations/demo-1 -Headers $h
```

- **Each user sees and deletes only their own chats.** Somebody else's answers 404, like one that never was.
- **Deleting is for good.** It removes the chat from Redis and a question that waits for a reply from PostgreSQL. An answer that is still being written for this chat is not saved. What stays: the answer cache, which has no user and no question in it, for up to `ANSWER_CACHE_TTL_SECONDS`, and the token counts in `usage_events`.
- **A chat is deleted after `SESSION_TTL_SECONDS` without use** (default 30 days), and keeps its last 50 turns. The model still reads only the last `MAX_HISTORY_MESSAGES` (default 10) messages.
- **A chat of 3 turns takes about 4 KB in Redis,** a full one of 50 turns about 62 KB. The 256 MB of Redis would hold about 65,000 chats of 3 turns, but the caches use the same memory. When it is full, Redis deletes roughly what was unused longest, so an old chat can disappear before its 30 days.
- **The list shows the 50 newest chats.** Older ones are still kept, and can be read by their `session_id`.
- **Questions that found nothing or failed are missing.** They are not kept, because a small model that reads an earlier "not found" tends to repeat it.
- **`awaiting_reply`** is true when the last answer is a [question back to the user](#questions-back-to-the-user): your next message is the reply. A chat that so far has only that question is not in the list.
- Chats from before this endpoint have no sources.

### Questions back to the user

"How much of a bank's shares may I own?" has one answer for a person and another for a company. With `ASK_USER=true` the model may ask which one, wait, and then answer:

```mermaid
flowchart TD
    Q["Question"] --> S["First search"] --> M["Model"]
    M -->|"calls ask_user"| P["Pause<br/>saved in PostgreSQL"]
    P --> A["Response: awaiting_reply = true<br/>answer = the question for you"]
    A --> R["Your next message<br/>same session_id"]
    R --> S2["Search again<br/>question + reply"] --> M2["Model"] --> E["Answer with sources"]
```

- **It asks once per question,** in at most 300 characters of plain text: no links, and no question about a password, code or card number. The model's own words reach you here without a citation check, so the code keeps them small.
- **While it waits, your next message is the reply,** whatever it says. To ask something else, start a new chat.
- **A pause lives in the table `paused_questions`** for `SESSION_TTL_SECONDS`, so it survives a restart. It holds the text of the question, the chat history and the passages found. It is deleted when the answer is ready. A question that never pauses writes nothing there.
- **An answer that used a reply is never cached.** It is only right for that reply.
- **After an update of the graph or of LangGraph, old pauses are dropped,** and the reply is handled as a new question. An expired pause is ignored at once, and deleted when the next question pauses.

| Setting | Default | Meaning |
|---|---|---|
| `ASK_USER` | `false` | `true` needs `DATABASE_URL` and the table `paused_questions`: run [`create-tables.sql`](#user-accounts-database) first |

**Why it is off:** the local `qwen2.5:7b` does not use it. It never asked in 9 tries with unclear questions, and listed every case instead. Amazon Nova Micro is not tested yet. The numbers and the reasons are in [ADR 0003](docs/adr/0003-pause-and-resume.md).

### API contract

`/api/v1/...` is the contract, written down in [docs/openapi.json](docs/openapi.json), and in [docs/openapi-admin.json](docs/openapi-admin.json) for the [admin API](#admin-api). Errors have one format ([RFC 9457](https://www.rfc-editor.org/rfc/rfc9457)), sent as `application/problem+json`:

```json
{
  "type": "about:blank",
  "title": "Service Unavailable",
  "status": 503,
  "code": "queue_full",
  "detail": "Too many ingest jobs waiting. Retry later.",
  "request_id": "3f0c9a"
}
```

- **Branch on `code`**, never on `detail` (its wording may change). One status can have several codes: 503 is `server_busy`, `queue_full`, `queue_unavailable`, `history_unavailable` or `database_unavailable`. For a code you don't know, fall back to `status`. All codes: `ErrorCode` in [errors.py](src/rag_shared/api/errors.py).
- **`validation_failed` (422)** also has `errors`: one `{field, message}` per bad field.
- **Changing the API:** a test fails when the code and its file differ. For a safe change (a new optional field, a new endpoint), raise the minor number of `CONTRACT_VERSION` in [main.py](src/rag_assistant/api/main.py), or `ADMIN_CONTRACT_VERSION` in [the admin API's main.py](src/rag_admin/api/main.py), run the command below and commit the file. A breaking change (a field removed, renamed or newly required) goes in `/api/v2`.

```powershell
python tools/export_openapi.py
```

Why it works this way: [ADR 0001](docs/adr/0001-api-contract.md), [ADR 0002](docs/adr/0002-login-replaces-api-keys.md) for login, [ADR 0003](docs/adr/0003-pause-and-resume.md) for questions back to the user, and [ADR 0004](docs/adr/0004-chat-page-in-the-browser.md) for the chat page.

### Admin API

A second, smaller app behind the [admin portal](#admin-portal). Its code is the `rag_admin` project (see [Project structure](#project-structure)). It loads no models and needs no Redis. None of the `/admin/...` paths exist on the chat API.

| Endpoint | Purpose |
|---|---|
| `POST /api/v1/auth/browser/login` | Admins only. Returns an access token, and puts the refresh token in a cookie that page scripts can't read |
| `POST /api/v1/auth/browser/refresh` | Uses the cookie, replaces it, and returns a new access token |
| `POST /api/v1/auth/browser/logout` | Ends the login and deletes the cookie |
| `POST /api/v1/auth/password-reset` | The same as in the chat API: a one-time code for a new password |
| `GET /api/v1/users/me`, `POST /api/v1/users/me/password` | Your own account and password |
| `GET /api/v1/admin/users` | Accounts, by page. Filters: `q` (part of the email or name), `role`, `is_active`; `sort` |
| `POST /api/v1/admin/users` | Adds an account and returns its one-time code. **409** when the email exists |
| `GET`, `PATCH /api/v1/admin/users/{user_id}` | One account. Change the name, email, role, or `is_active` |
| `POST /api/v1/admin/users/{user_id}/password-reset` | A new one-time code. The old password and all logins stop working at once |
| `GET /api/v1/admin/users/{user_id}/sessions` | The user's active logins: app, address, browser, last use |
| `DELETE /api/v1/admin/users/{user_id}/sessions`, `.../sessions/{session_id}` | Ends all of them, or one |
| `GET /api/v1/admin/audit-logs` | Who changed what, newest first. Filters: `actor_id`, `action`, `target_id`, `from`, `to` |
| `GET /api/v1/admin/usage` | Chats, cache hits, LLM calls and tokens per day (UTC), for everyone or one `user_id` |
| `GET /health`, `GET /ready` | The process answers; the database answers |

The three `/auth/browser/...` endpoints answer 403 unless the `Origin` header is exactly `ADMIN_ORIGIN`, so that another website can't use the cookie.

- **What ends a user's logins:** disabling the account, a new role, a new email and a password reset. It counts on the next request.
- **The last active admin stays.** Demoting or disabling that account answers **409**, also when two admins do it to each other at the same moment.
- **Accounts are disabled, never deleted,** so the audit log keeps its names.
- **Every change is in the audit log**, saved in the same transaction: if the log can't be written, nothing changes. Neither API may edit or delete a row. An ingest and a retry from the chat page are logged too.

| Setting | Default | Meaning |
|---|---|---|
| `DATABASE_URL`, `JWT_SECRET`, `ADMIN_ORIGIN` | none, required | The database user is `rag_admin`. `ADMIN_ORIGIN` is the portal's address, like `https://admin.example.com` |
| `LOGIN_RATE_LIMIT_PER_MINUTE` | `10` | See [Login limit](#login-limit) |
| `SETUP_TOKEN_HOURS` | `24` | How long the one-time code of a new account works |

To start it without Docker:

```powershell
$env:DATABASE_URL = "postgresql://rag_admin:dev-admin@127.0.0.1:5432/rag"
$env:ADMIN_ORIGIN = "http://localhost:8080"
$env:JWT_SECRET = python -c "import secrets; print(secrets.token_urlsafe(48))"
uvicorn rag_admin.api:app --port 8001
```

Use a new terminal, because these settings replace the ones in `.env`. **Give each API its own `JWT_SECRET`**, so that neither can sign tokens for the other. Each one refuses the other's tokens in any case.

## Run with Docker

```powershell
docker compose up --build
```

This starts the API, the ingest worker, Redis, PostgreSQL, the [chat page](#chat-page) and the [admin portal](#admin-portal). PostgreSQL is for the [user accounts](#user-accounts-database): add its tables first, or nobody can log in. Ollama runs on your host by default; to run it in Docker too, add `--profile ollama`.

The Chroma database in Docker starts empty, so [log in](#log-in) as an admin and index the sample documents once. The API answers at once with a job; ask for the job until its `status` is `done`:

```powershell
$job = Invoke-RestMethod -Method Post -Uri http://localhost:8000/api/v1/ingest -Headers $h -ContentType "application/json" -Body '{}'
```

```powershell
Invoke-RestMethod -Uri "http://localhost:8000/api/v1/jobs/$($job.id)" -Headers $h
```

The `worker` service runs the job. It loads the embedding model on its first job (about 2 GB more RAM). Follow it with `docker compose logs -f worker`. It also serves its own `/metrics` on port 9101 inside the Docker network (not published to your machine); with `--profile monitoring`, Prometheus scrapes it and Loki keeps its logs.

To look at the queue, see [Redis keys](#redis-keys). For jobs that failed, see [Failed jobs](#failed-jobs-dead-letter-list).

On the first start, the API downloads about 3 GB of models into the `hf-cache` volume while it warms up. This can take a long time (about 25 minutes in one test); later starts take about 35–40 s. Follow it with `docker compose logs -f api` and wait for `Warm-up finished`.

To check the retrieval quality of the index in Docker:

```powershell
docker compose exec api python tools/evaluate.py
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

Where to see the times (for developers; the chat page and the `/api/v1/chat` response don't show them):

- **Logs:** the `Chat completed` line has `timings_ms`, for example `{"embed": 169.4, "dense": 3.5, "bm25": 2.7, "rerank": 1293.7, "context": 0.0, "llm": 7117.7}`. A cache hit or small talk has `{}`, because no step ran.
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

Never cached: "Không tìm thấy thông tin này trong tài liệu." and the other fixed replies (the next try may work), small talk (already instant), and an answer that used your [reply to a question](#questions-back-to-the-user).

### When saved answers stop being used

The keys are versioned: what can change an answer is part of its key. A change makes a new key, so the old answer is never read again. Nothing has to be deleted; old entries expire by themselves.

```text
rag:answer:v1:<index version>:<hash of question, prompt, models, settings>
rag:embedding:v1:<hash of embedding model, text>
```

| What happens | Result |
|---|---|
| Ingest adds, edits or removes a document | Every saved answer misses: the index version is a fingerprint of the indexed chunks |
| An ingest finishes while a question is being answered | The user gets the answer, but it is not saved: it may mix old and new documents |
| A chat, embedding or reranker model, a `*_TOP_K`, `RERANK_CANDIDATES`, `MAX_AGENT_TOOL_CALLS`, `MAX_HISTORY_MESSAGES`, `ASK_USER`, the system prompt or the tools change | Every saved answer misses |
| The stored format, or code that shapes answers or vectors, changes | **You raise a version by hand** in [versions.py](src/rag_assistant/cache/versions.py) (`v1` → `v2`). A test fails if the stored format changes without it; other code changes are yours to remember |
| 7 days pass | The answer expires (`ANSWER_CACHE_TTL_SECONDS`) |
| Redis reaches 256 MB (in Docker) | Redis removes the least recently used entries |

A new setting that can change answers must be added to `ANSWER_SETTINGS` in [rag_agent.py](src/rag_assistant/agent/rag_agent.py).

To see the keys: `docker compose exec redis redis-cli --scan --pattern "rag:answer:*"`

### Where the caches live

Only in Redis, never in the API's own memory. All API workers share them, and they survive API restarts.

If Redis goes down, every lookup is a miss: the app gets slower, never broken. Only the first request waits for the failed connection (about 8 s when the container is stopped). After that the app skips Redis, and a background thread checks every second until it answers.

| Setting | Default | Meaning |
|---|---|---|
| `REDIS_URL` | none, required | The app refuses to start without it. Docker sets it |
| `ANSWER_CACHE_TTL_SECONDS` | `604800` (7 days) | How long an answer is kept. `0` = off |
| `EMBEDDING_CACHE_TTL_SECONDS` | `604800` (7 days) | How long a vector is kept. `0` = off |
| `AUTH_CACHE_TTL_SECONDS` | `0` (off) | How long a login check is kept. Logout deletes the copy, but a disabled user or a new role can take this long to count |

An `.env` copied from an older `.env.example` may still have `ANSWER_CACHE_TTL_SECONDS=3600` (1 hour). `ANSWER_CACHE_SIZE` and `EMBEDDING_CACHE_SIZE` no longer do anything: if you had `ANSWER_CACHE_SIZE=0`, set `ANSWER_CACHE_TTL_SECONDS=0`.

### How to see it

- **Chat page:** the line **Các bước xử lý** under the answer says **Từ bộ nhớ đệm** instead of **Câu trả lời mới**. Opened, it shows "Lấy câu trả lời từ bộ nhớ đệm".
- **Logs:** `Chat completed` has `cache_status`:

  | Value | Meaning |
  |---|---|
  | `hit` | Answered from the cache shared by all chats |
  | `chat_hit` | Answered from this chat's cache (the same question earlier in this chat) |
  | `miss` | Not in either cache, so the agent searched and answered |
  | `chat_miss` | The chat already had a document question, so only this chat's cache was checked |
  | `off` | `ANSWER_CACHE_TTL_SECONDS=0` |
  | `not_checked` | Small talk, or no documents are indexed |

- **Grafana:** the **answer cache hit ratio** panel (see [Monitoring](#monitoring)).

## Chat page

Open `http://localhost:8501` and log in with your email and password. The API refuses a login from any other address, so the page sends `http://127.0.0.1:8501` on to this one. A new user first opens **Bạn có mã đặt mật khẩu?** (do you have a code to set a password?) and chooses a password with the one-time code from an admin:

![Login page: the form for email and password, and below it the open form for a one-time code and a new password](docs/images/chat-login.png)

Then chat with your documents. Here, an admin is logged in:

![Chat page for an admin: an answer with numbered citations and a card for each source, and in the sidebar the conversations by age, the ingest button and the account](docs/images/chat-ui.png)

An empty conversation offers four example questions. They are in `EXAMPLES` in `web/chat/src/lib/app.ts`: change them when your documents are about something else. Without indexed documents the page says so instead.

Each answer shows:
- the answer, with citations numbered `[1]`, `[2]`... Point at one to see its file and page. A click marks its card below;
- **Nguồn tham khảo** (sources): a card for each, with the file, the page and the score;
- **Sao chép** (copy): the answer as Markdown, with its sources;
- **Các bước xử lý** (steps), with **Câu trả lời mới** (fresh answer) or **Từ bộ nhớ đệm** (from the cache) and the time. Opened, it shows what the agent did (searches and their queries, or a direct reply to small talk) and the **Mã yêu cầu** (request ID): paste it into Grafana to see that request's logs.

Enter sends a question, and Shift+Enter starts a new line. On a phone's keyboard, Enter starts a new line too.

The sidebar shows whether the API is up, how many chunks are indexed and who is logged in. On a phone it opens with **Menu**. Its controls:

| Control | User | Admin |
|---|---|---|
| **Cuộc trò chuyện mới** (new conversation) | Yes | Yes |
| The [old conversations](#old-conversations), by age: **Hôm nay** (today), **Hôm qua** (yesterday) and so on. A click opens one, and the next question continues it. The bin deletes one, after a confirmation | Yes | Yes |
| **Nạp tài liệu** (ingest documents) | Not shown | Indexes `data/documents`, and shows the result when the job is done. The worker goes on if you close the page |
| **Lần nạp bị lỗi** (failed ingests), each with **Thử lại** (retry) | Not shown | Shown only when a job has [failed](#failed-jobs-dead-letter-list). A retry waits for its result like an ingest does |
| **Đổi mật khẩu** (change password) | Yes | Not shown: admins use the [portal](#admin-portal) |
| **Đăng xuất** (log out) | Yes | Yes |

How a question gets to the API:

```mermaid
flowchart LR
    B["Browser"] --> C["Caddy<br/>ui, port 8501"]
    C -->|"files"| F["React app"]
    C -->|"/api/v1/..."| A["Chat API<br/>port 8000"]
```

- **The access token is only in the page's memory** and lasts 15 minutes. The refresh token is in a cookie that scripts can't read and that goes only to the login endpoints.
- **The page refreshes its login by itself,** also after a reload, and all tabs share one login. After 7 days without use, or 30 days in all, the form comes back. Once you log in again, the question you had just asked gets its answer.
- **After a reload the page is empty.** The chat is the first one in the sidebar's list. Opened from there, an answer has its sources, but not its time, request ID and steps.
- **You can leave a question that is still being answered,** for a new or an old conversation. Its chat is in the list when the answer is ready.
- **An answer can't load anything or send you anywhere.** The page shows Markdown without HTML, pictures and links, and a strict Content Security Policy allows only the page's own files. Otherwise a text hidden in a document could make the model write a picture whose address carries your chat to another server.
- **Caddy passes on only `/api/v1/...`,** with bodies of at most 1 MB. It hides `/auth/login` and `/auth/refresh`, which put the refresh token in the answer: those are for scripts, on port 8000.
- Asking the same question again returns the saved answer in milliseconds, with its sources. See [Caching](#caching) for when that happens.
- Errors are shown as plain messages, chosen by the `code` of the [API's error](#api-contract). A question that failed is sent again only when you click **Hỏi lại** (ask again).

| Setting | Default | Meaning |
|---|---|---|
| `CHAT_ORIGIN` | none | The address of the page, like `https://chat.example.com`. Docker Compose sets it. Empty: nobody can log in on the page, only scripts |

To change the page, see [Work on the pages](#work-on-the-pages).

## Admin portal

A separate web app where admins manage the accounts. With Docker, open `http://localhost:8080` and log in with an admin account. `http://127.0.0.1:8080` leads there too.

The accounts and numbers in these pictures are made up.

Your own password and the logout are in the menu behind your email address, at the top right.

**Users:** search, filter and sort accounts, and add one. You see who is disabled, locked after wrong passwords, or has no password yet.

![Users page: a search box, two filters and a table of accounts with role, status, last login and creation date](docs/images/portal-users.png)

A new account gets a one-time code, which the portal calls a token. It is shown only once: send it to the user yourself, there is no email service.

![Dialog with the setup token of a new user, a copy button and the time until which it works](docs/images/portal-token.png)

**One user:** change the name, email or role, disable or enable the account, issue a new code, and see and end its logins.

![Page of one user: profile, access, logins with address and browser, and what admins did with the account](docs/images/portal-user.png)

**Audit log:** who did what, when and from which address, with the old and new values.

![Audit log with filters. One entry is open and shows that a role changed from admin to user](docs/images/portal-audit-log.png)

**Usage:** chats, cache hits, LLM calls and tokens per day, for everyone or one user. The last 7, 30 or 90 days are one click, other periods have two date fields.

![Usage page: buttons for the period, six totals and a bar chart of the chats per day](docs/images/portal-usage.png)

How a request gets to the data:

```mermaid
flowchart LR
    B["Admin's browser"] --> C["Caddy<br/>admin-ui, port 8080"]
    C -->|"files"| F["React app"]
    C -->|"/api/..."| A["Admin API<br/>port 8001"]
    A --> D[("PostgreSQL")]
```

- **The access token is only in the page's memory** and lasts 15 minutes. The refresh token is in a cookie that scripts can't read and that goes only to the login endpoints. A reload logs you in again with it.
- **Several tabs share one login.** They take turns when they refresh, because each refresh token works once.
- **A strict Content Security Policy** allows only the app's own scripts and styles, and no other site may show the portal in a frame.

## Work on the pages

Both pages are in `web/`: React, TypeScript, Vite and Tailwind, with one list of packages.

| Folder | Is |
|---|---|
| `web/chat/` | The [chat page](#chat-page), in Vietnamese |
| `web/admin/` | The [admin portal](#admin-portal), in English |
| `web/shared/` | What both use: login and token refresh, the API client, buttons and fields, colours, the web server's rules |

`chat/` and `admin/` never import each other, and `npm run check` fails if they do.

There is no component library: dialogs and menus are the browser's own (`<dialog>`, `popover`), and the icons are in `web/shared/components/ui/icons.tsx`. Many libraries add `<style>` tags, which the Content Security Policy blocks.

You need Node 24. For daily work, start the [chat API](#run-the-api) on port 8000 with `CHAT_ORIGIN=http://localhost:8501`, or the admin API [on port 8001](#admin-api), and then:

```powershell
cd web
npm ci
npm run dev:chat   # or dev:admin. http://localhost:5173, reloads on every change
npm run check      # types and lint, for both
npm test           # unit tests, for both
npm run e2e:chat   # or e2e:admin. Chrome against the real API; needs PostgreSQL and Chrome
```

The browser tests start the real API on a new, empty database and delete it afterwards. The chat's models are stand-ins, so no Ollama is needed.

They serve the page with Vite. To test the real web server instead, start the image on the same port first, and the tests use it:

```powershell
docker run -d --rm --name chat-e2e -p 127.0.0.1:4174:4174 -e SITE_ADDRESS=:4174 -e CHAT_API=host.docker.internal:8012 local-agentic-rag-ui:dev
docker run -d --rm --name portal-e2e -p 127.0.0.1:4173:4173 -e SITE_ADDRESS=:4173 -e ADMIN_API=host.docker.internal:8011 local-agentic-rag-admin-ui:dev
```

Do that too if the tests suddenly can't connect to `localhost:4173` or `4174`: on one Windows PC, Vite's process sometimes crashed during a run (Node 24.15.0).

**After a change in an API,** run `python tools/export_openapi.py`, then `npm run types`. It writes each page's `src/api/schema.d.ts` from `docs/openapi.json` and `docs/openapi-admin.json`, so the type check shows every call that no longer fits. CI fails when a file is out of date.

`npm ci` runs no install scripts, and `npm install` refuses versions younger than 7 days (`web/.npmrc`): most stolen npm packages are found and removed within days.

## Browse the vector index

A read-only page to inspect the local Chroma index (`CHROMA_PATH`): chunks per file, text filter, and each chunk's text, metadata and vector.

```powershell
uv run --extra tools streamlit run tools/chroma_browser.py --server.port 8502
```

It opens the files directly (Chroma runs embedded, there is no server), so it shows the index of an API that runs on your machine, not the Docker `chroma-data` volume. Press **Reload from disk** after an ingest.

## Rate limiting

Each user can send at most `RATE_LIMIT_PER_MINUTE` requests per minute to `/api/v1/chat` and `/api/v1/ingest` together. Polling `GET /api/v1/jobs/<id>` and reading or deleting `/api/v1/conversations` are not counted. One uncached chat keeps the local model busy for up to a minute, so one user must not be able to fill the queue for everyone.

```mermaid
flowchart TD
    A["Request<br/>POST /api/v1/chat or /api/v1/ingest"] --> B{"Logged in?"}
    B -->|no| R1["401 Unauthorized<br/>not counted"]
    B -->|"yes: client = user ID"| C["Count this request<br/>Redis INCR, one key per minute"]
    C <--> S[("Redis<br/>key expires after 60 s")]
    C --> D{"Count over<br/>RATE_LIMIT_PER_MINUTE?"}
    D -->|yes| R2["429 Too Many Requests<br/>Retry-After: seconds left"]
    D -->|no| E["Chat or ingest runs"]
```

It uses a **fixed window**: one counter per user per clock minute, which starts again at 0 when the minute changes.

```text
RATE_LIMIT_PER_MINUTE=3, one user

10:41  ✓ ✓ ✓ ✗ ✗     4th and 5th request → 429, Retry-After = seconds until 10:42
10:42  ✓ ...         new minute, new counter
```

| Setting | Default | Meaning |
|---|---|---|
| `RATE_LIMIT_PER_MINUTE` | `0` | Requests per user per minute. `0` turns it off |

- **Where it counts:** in Redis, shared by all workers.
- **Redis down:** requests are allowed (fail open) and one WARNING is logged, so an outage never blocks chat.
- **Not limited:** `/health`, `/ready` and `/metrics`. The login has [its own limit](#login-limit). A request without a valid login gets 401, and an ingest by someone who is not an admin gets 403, before it is counted.
- **Visible in Grafana:** 429s are counted in `rag_http_requests_total{status="429"}`, and each one logs `Rate limit exceeded` with the user's ID.

Try it with `RATE_LIMIT_PER_MINUTE=3`. An empty message is rejected without calling the model, but still counts. [Log in](#log-in) first:

```powershell
1..4 | ForEach-Object {
  try { Invoke-WebRequest -Method Post -Uri http://localhost:8000/api/v1/chat -Headers $h -ContentType "application/json" -Body '{"message":""}' | Out-Null }
  catch { "$($_.Exception.Response.StatusCode.value__) Retry-After=$($_.Exception.Response.Headers['Retry-After'])" }
}
# 422, 422, 422, 429 Retry-After=37
```

### Login limit

Each address can send at most `LOGIN_RATE_LIMIT_PER_MINUTE` (default `10`, `0` = off) requests per minute to each of the login and password endpoints. It slows down guessing over many accounts; the [login lock](#passwords-and-the-login-lock) protects one account. The chat API counts in Redis. The admin API has no Redis and is one process, so it counts in memory.

In the chat API, refreshes have their own, higher limit: `REFRESH_RATE_LIMIT_PER_MINUTE` (default `120`, `0` = off). Every opening of the chat page is one refresh, and everyone in an office can have the same address. In the admin API they share the lower one.

**Which address counts:** the one that connected, unless it is listed in `FORWARDED_ALLOW_IPS`. Then the API believes its `X-Forwarded-For`. On the servers that is exactly one container, so a client can't make up an address. Never put `*` there on a server. In local Docker the chat API believes nobody, so all users of the chat page share the address of its web server.

## Capacity and concurrency

FastAPI runs every `def` endpoint in one pool of **40 threads**. A chat holds its thread for the whole LLM call, which can take minutes. Without a limit, 40 slow chats take every thread, and the next request of any kind waits.

| Endpoint | Runs as | Why |
|---|---|---|
| `/health`, `/metrics` | `async def`, on the event loop | Never wait for a thread. A health check stuck behind chats gets a healthy server restarted. They never call Redis either: the queue numbers in `/metrics` are read by a background thread (see [Ingest jobs](#ingest-jobs)) |
| `/api/v1/chat`, `/api/v1/ingest`, `/api/v1/conversations`, `/ready` | `def`, in the thread pool | They make blocking calls (LLM, models, Chroma, Ollama, Redis) |

**Chat limit.** At most `MAX_CONCURRENT_CHATS` chats run at once in the API. One more gets an immediate **503** with `Retry-After: 5` instead of waiting. Refusing fast is better than queueing: a waiting request still holds a thread and a connection, and the client can retry or go elsewhere. Refused chats count as `rag_chat_failures_total{reason="busy"}`.

| Setting | Default | Meaning |
|---|---|---|
| `MAX_CONCURRENT_CHATS` | `8` | Chats running at once. `0` = no limit. Keep it well below 40, and near what the LLM can really serve in parallel (Ollama runs only a few requests at once; the rest wait inside Ollama anyway) |
| `SESSION_TTL_SECONDS` | `2592000` (30 days) | Chat history in Redis is deleted after this long without use. With `ASK_USER=true`, a question also waits this long for its reply |

### Load test

`tools/stub_server.py` runs the real API with fake models and an LLM that only sleeps, so you can measure the server without Ollama. `tools/load_test.py` sends N chats at once and probes `/health` and `/ready` meanwhile:

```powershell
uv run python tools/stub_server.py --port 8765 --llm-seconds 2 --max-chats 8
```

```powershell
uv run python tools/load_test.py --url http://127.0.0.1:8765 --chats 60
```

60 chats at once, LLM 2 s each, measured on a laptop:

| | Chats | `/ready` max (sync) | `/health` max (async) |
|---|---|---|---|
| No limit (`--max-chats 0`) | 60 × 200; 20 of them waited 2 s more for a free thread | **1942 ms** | 111 ms |
| Limit 8 | 8 × 200 in 2.1 s, 52 × 503 in 0.12 s | 76 ms | 112 ms |

To load-test the real stack, point `--url` at it and pass `--token` with an access token (`$login.access_token` from [Log in](#log-in)). Every chat is a real LLM call.

### One process or several

The API runs as **one process** by default (`WEB_CONCURRENCY=1` in the Dockerfile). What is shared through Redis, and what each process keeps for itself:

| State | Where it lives |
|---|---|
| Answer and embedding caches, rate-limit counters | Redis |
| Chat history | Redis |
| Index version | Redis key `rag:index_version:<collection>` |
| Ingest jobs | Redis queue |
| Models (embedder, reranker) | Each process loads its own copy (GBs of RAM) |
| BM25 index, Chroma vector index | Each process keeps an in-memory copy of the files |

When another process changes the index (the `worker` service), it publishes the new index version. Before each chat the API compares versions (one Redis GET) and reloads its copies only when they differ. Without that, the API kept searching the old index until restart: embedded Chroma loads its vector index into each process, and a second process's new vectors are not in that copy.

More API processes are possible with `INGEST_WORKER=external` (as in `docker-compose.yml`): then only the separate worker writes to Chroma, and the API only reads. Set `WEB_CONCURRENCY` on the `api` service. Each extra process loads the models again (GBs of RAM), and `MAX_CONCURRENT_CHATS` counts per process. With `INGEST_WORKER=thread` the API refuses to start when `WEB_CONCURRENCY` > 1, because every process would get its own writer.

## Background jobs

Indexing can take minutes: every new chunk is embedded. So `POST /api/v1/ingest` does not index. It checks the path, stores a **job**, and answers **202 Accepted** with the job and a `Location: /api/v1/jobs/<id>` header. One **ingest worker** runs the jobs, in order, one at a time. The client (the chat page too) asks `GET /api/v1/jobs/<id>` until the job is `done` or `failed`.

```mermaid
flowchart LR
    C["Client"] -->|"POST /api/v1/ingest"| A["API"]
    A -->|"202 + job ID"| C
    A -->|"store job"| Q[("Queue<br/>Redis")]
    W["Ingest worker<br/>exactly one"] -->|"take the next job"| Q
    W -->|"embed + write"| DB[("Chroma")]
    W -->|"publish index version"| Q
    C -->|"GET /api/v1/jobs/id"| A
```

| Setting | Default | Meaning |
|---|---|---|
| `INGEST_WORKER` | `thread` | `thread`: the API runs the worker in a background thread (simple, one process). `external`: a separate process runs it (`python -m rag_assistant.worker`, the `worker` service in Docker) |
| `WEB_CONCURRENCY` | `1` | API processes (read by uvicorn). More than 1 needs `INGEST_WORKER=external` |
| `MAX_QUEUED_JOBS` | `20` | Jobs that may wait in the queue. One more gets **503** + `Retry-After: 30`. 0 = no limit |
| `WORKER_METRICS_PORT` | `9101` | Port of the separate worker's own `/metrics` (job counters and durations). 0 = off. Unused in `thread` mode: the API's `/metrics` has them |

**Exactly one worker.** It is the only code that writes to the index, and embedded Chroma supports one writing process. Two ingests never run at the same time.

### Queue features at a glance

The queue is five Redis keys and one worker. This is everything it does; the sections below explain each part.

| Area | Feature | What it does |
|---|---|---|
| API | Answers at once | `POST /api/v1/ingest` returns **202** + `Location: /api/v1/jobs/<id>`. The indexing happens in the worker |
| | Job status | `GET /api/v1/jobs/<id>`: `queued` → `running` → `done` (with `result`) or `failed` (with `error`). Polling is not rate-limited |
| | Client isolation | A client sees only its own jobs. Another client's job ID answers 404 |
| | Checked before queueing | A path outside `data/documents` (400) or a missing one (404) is refused at once and never takes a place in the queue |
| Delivery | First in, first out | Jobs run in the order they arrived, one at a time |
| | Atomic claim | `LMOVE` moves a job ID from the queue to the claimed list in one step: no job is taken twice, and none is lost in between |
| | Crash recovery | Jobs left in the claimed list go back to the front of the queue when a worker starts (at-least-once delivery) |
| | Poison jobs | A job that kills the worker 3 times is marked `failed` instead of looping forever |
| | Errors | A job that raises an error is `failed` at once (not retried). Its `error` gives the job ID to find in the worker log, not internal details |
| | Dead-letter list | Jobs that raised or were given up go on a list of [failures a human must look at](#failed-jobs-dead-letter-list) |
| One writer | Exactly one worker | Only the worker writes the index. It runs in the API (`INGEST_WORKER=thread`) or as its own process (`external`) |
| | Startup guards | The API refuses to start in a setup with two writers (`thread` with `WEB_CONCURRENCY` > 1) |
| | Worker heartbeat | `rag:jobs:worker` shows that a worker is alive. The metrics and the `IngestWorkerDown` alert use it |
| | Safe to run twice | Stable chunk IDs, upsert then delete stale chunks, and an index version from a content hash: running a job again gives the same index |
| | Other processes see the change | After each job the index version is published in Redis; API processes notice it and reload before their next chat |
| Load protection | Queue limit | At most `MAX_QUEUED_JOBS` (20) waiting jobs. The next request gets **503** + `Retry-After: 30` |
| | Deduplication | The same client and path, while the first job is still waiting, gets that job back (same ID) |
| | Fails closed | Redis down: **503** + `Retry-After: 10`, never a 202 for a job that was not stored |
| | Rate limit | `POST /api/v1/ingest` counts toward each client's [rate limit](#rate-limiting) (429) |
| Durability | Append-only file + snapshots | Redis logs every write and syncs it to disk each second: a Redis crash loses at most about 1 s of jobs |
| | Never evicted | The queue and the records of unfinished jobs have no TTL, so a full Redis (`volatile-lru`) never drops them |
| | Retention | Finished jobs stay readable for 7 days, then expire |
| | Safe switch to AOF | [`deploy/redis-enable-aof.sh`](deploy/redis-enable-aof.sh) turns AOF on without Redis starting empty. The deploy runs it |
| Shutdown | Graceful stop | On SIGTERM the running job finishes first: 2 min grace for the external worker; in thread mode the API waits up to 110 s |
| Observability | Metrics | Queue depth, oldest wait, running time, worker heartbeat, outcomes, retries, wait and run times: see [Ingest jobs](#ingest-jobs) in Monitoring |
| | Alerts | Worker down, queue stuck, job hung, jobs failing, queue unreadable: see the [runbook](#runbook-ingest-queue-alerts) |
| | One ID in every log line | The API's "Ingest job queued" line has the `request_id` and the `job_id`; every worker line has the `job_id` |

### Redis keys

| Key | Type | Holds | Expires |
|---|---|---|---|
| `rag:jobs:queue` | list | IDs of waiting jobs (pushed on the left, taken from the right) | Never |
| `rag:jobs:claimed` | list | IDs of the jobs a worker is running | Never |
| `rag:jobs:job:<id>` | string (JSON) | The job: `status`, `relative_path`, `client`, `attempts`, times, `result` or `error` | 7 days after it finishes; never before |
| `rag:jobs:worker` | string | Set while a worker runs (the heartbeat) | 6 s, renewed every 2 s |
| `rag:jobs:failed` | sorted set | The dead-letter list: IDs of failed jobs a human should look at, scored by when they failed. Only an index: the records stay in `rag:jobs:job:<id>` | Never as a key; an entry leaves when its job record expires (7 days) |

To look at them on your local stack:

```bash
docker compose exec redis redis-cli LRANGE rag:jobs:queue 0 -1
docker compose exec redis redis-cli LRANGE rag:jobs:claimed 0 -1
docker compose exec redis redis-cli EXISTS rag:jobs:worker
docker compose exec redis redis-cli ZRANGE rag:jobs:failed 0 -1 WITHSCORES
```

### Failed jobs (dead-letter list)

A job that **raised an error** or was **given up** (it stopped the worker 3 times) goes on the dead-letter list: failures a human must look at. A job whose file was deleted before it ran (`Document path was not found`) does not: the client already got the error, and retrying cannot bring the file back. The job record and its list entry are saved in one atomic step, so they never disagree.

Admins see them in the sidebar of the [chat page](#chat-page), under **Lần nạp bị lỗi**, and can retry each one there. The dashboard only counts them. The same through the API (`$h` comes from [Log in](#log-in)):

```powershell
$failed = (Invoke-RestMethod -Uri http://localhost:8000/api/v1/failed-jobs -Headers $h).jobs
$failed | Format-Table id, relative_path, attempts, error
Invoke-RestMethod -Method Post -Uri "http://localhost:8000/api/v1/failed-jobs/$($failed[0].id)/retry" -Headers $h
```

Find out why it failed before you retry: search its `job_id` in the [job_id box](#ingest-jobs) of the dashboard.

- **A retry is a new job.** It belongs to the admin who asked for it, so they can follow it. The old job leaves the list and stays `failed` as history.
- **Two retries at once queue one job.** The second one gets a 404.
- **When the queue is full,** the retry is refused (503) and the job stays on the list.
- **When the file is gone,** the new job fails with `Document path was not found` and does not come back on the list.

### Not built yet

- **Job timeout.** A job that hangs blocks the only worker. It now shows on the dashboard and fires `IngestJobHung`, but nothing stops it (see the last row of the table below).
- **Retries for errors.** Only crashes are retried; a job that raises an error fails at once and goes on the [dead-letter list](#failed-jobs-dead-letter-list).
- **Alert notifications.** Alerts show in Prometheus only: no Alertmanager, Slack or email yet.
- **Writer lease.** Nothing stops you from starting a second worker, which would be a second writer. A lock in Redis would close that gap.
- **One Redis.** No failover: while Redis is down, ingest is down. Chat keeps working, because the caches fail open.
- **More than one worker.** It needs a shared vector store first. Another queue (SQS, RabbitMQ, Kafka) would not help: the one-writer limit comes from embedded Chroma, not from Redis.

### When things go wrong

| Situation | What happens |
|---|---|
| Bad path, or a file that does not exist | 400 / 404 at once; nothing is queued |
| Redis down | `POST /api/v1/ingest` answers **503** with `Retry-After`. The caches fail open, but the queue fails closed: no 202 for a job that was not stored |
| Queue full (`MAX_QUEUED_JOBS` waiting) | **503** + `Retry-After: 30`; nothing is stored. Backpressure: the queue cannot grow without limit. 503 means the system is full; the per-client rate limit answers 429 |
| The same request twice (double click, client retry) | While the first job is still waiting, the client gets **that job** back (same ID). A job that already started is never reused: it may have read the files before the change. Per client, so nobody gets a job they cannot read |
| Ingest raises an error | The job is `failed` and goes on the [dead-letter list](#failed-jobs-dead-letter-list); its `error` gives the job ID to find the details in the worker log. The next job still runs |
| Worker stopped (`docker compose stop`, deploy) | SIGTERM: it finishes the current job, then exits. Docker waits up to `stop_grace_period` (2 min). In thread mode the API does the same: on shutdown it waits up to 110 s for the running job, and `deploy/compose.prod.yml` gives the `api` service a 2 min grace period (Docker's default is 10 s) |
| Worker killed mid-job (crash, out of memory) | The job stays *claimed*. The next worker start puts it back at the front of the queue and runs it again (`attempts` = 2). Running ingest twice is safe: unchanged files are skipped |
| A job that kills the worker every time | After 3 attempts it is marked `failed` (outcome `gave_up`) and goes on the dead-letter list, instead of looping forever |
| Redis crashes (killed, power loss) | Redis logs every write to its append-only file (AOF) and syncs it to disk every second, so at most about 1 s of jobs is lost. Snapshots alone could lose up to 60 s (dev) or an hour (prod) |
| Worker hangs (stuck, not crashed) | Visible, not fixed: `rag_jobs_current_run_seconds` keeps climbing and `IngestJobHung` fires after 30 min. The job stays `running` until the worker restarts (no job timeout). The heartbeat cannot show it: it comes from its own thread and keeps going while a job hangs |

**Redis eviction.** Redis runs with `--maxmemory-policy volatile-lru`: when it is full, it evicts only keys that have a TTL (caches, chat sessions, rate-limit counters). The queue has no TTL, so it is never evicted, and neither are the records of jobs that are waiting or running: they get their TTL only when they finish (kept 7 days). Otherwise a full Redis could evict a waiting job's record, and the worker would drop the job without a trace. With `allkeys-lru`, a full Redis could drop the queue itself. The queue's size limit also caps how much of Redis the jobs can use.

**Redis persistence.** Redis keeps its data in memory and confirms a write before it is on disk. `--appendonly yes` makes it append every write to a log (the AOF, like a database's write-ahead log) and sync it each second. Careful when you turn it on for a Redis that already has data: a Redis that *starts* with `--appendonly yes` and finds no AOF starts **empty**, without reading its old snapshot (`dump.rdb`). Turn AOF on while Redis runs first; [`deploy/redis-enable-aof.sh`](deploy/redis-enable-aof.sh) does that and waits until the AOF is written. The deploy runs it before `docker compose up -d`. For your local stack, run it in Git Bash before `docker compose up -d`:

```bash
sh deploy/redis-enable-aof.sh
```

## Monitoring

```powershell
docker compose --profile monitoring up -d --build
```

| Tool | URL | Role |
|---|---|---|
| Grafana | http://localhost:3000/d/rag-api/rag-api | Dashboard (view without login) |
| Prometheus | http://localhost:9090/targets | Scrapes `api:8000/metrics` and `worker:9101/metrics` every 15 s. Firing alerts: http://localhost:9090/alerts |
| Loki | via Grafana | Stores the API's and the worker's JSON logs |
| Alloy | http://localhost:12345 | Ships the `api` and `worker` container logs to Loki |

The dashboard shows chats, answer cache hit ratio, failures by reason, LLM calls per chat, requests per second, p95 latency per route and per step (`embed`, `dense`, `bm25`, `rerank`, `context`, `llm`), the average time per step (slowest first), login cache hits and misses, the API logs, and an [Ingest jobs](#ingest-jobs) row.

![Grafana dashboard for the RAG API](docs/images/grafana-dashboard.png)

Grafana loads the dashboard from `monitoring/grafana/dashboards/` when it starts. After editing that file, run `docker compose restart grafana` to see the change.

Every log line is one JSON object with a `request_id`. Type a request ID in the `request_id` box to see only that request's lines:

![Logs filtered by one request ID](docs/images/grafana-request-id.png)

Logs hold IDs, counts, lengths and timings, never question or answer text, keys or headers. Metric labels have a small fixed set of values: unknown URLs are counted as `other`, and request IDs and job IDs are never labels.

### Ingest jobs

The **Ingest jobs** row answers four questions: is the worker alive, is the queue keeping up, are jobs failing, and which jobs need a human.

![The Ingest jobs row after the break-it checks](docs/images/grafana-ingest-jobs.png)

This is the row after the [break-it checks](#check-it-by-breaking-it) below: 3 jobs waited while the worker was stopped, then drained; one job ran again after the worker was killed (Retries); a corrupt PDF failed (`error`) and is on the dead-letter list. With so few jobs the p95 lines are rough bucket estimates (the real waits were about 3 min): read them next to the average.

| Panel | Metric | Where it is measured |
|---|---|---|
| Queued · Running | `rag_jobs_queued`, `rag_jobs_running` | Read from Redis by the API |
| Worker | `rag_jobs_workers_active` (heartbeat in Redis) | Read from Redis by the API |
| Oldest wait | `rag_jobs_oldest_wait_seconds`: age of the next job to run | Read from Redis by the API |
| Dead-letter list | `rag_jobs_dead_letter`: failed jobs to look at | Read from Redis by the API |
| Throughput (jobs/min) by outcome | `rag_jobs_finished_total{outcome}`: `done`, `not_found`, `error`, `gave_up` | Counted by the worker |
| Processing time (p95 and average) | `rag_job_duration_seconds` | Counted by the worker |
| p95 wait in the queue | `rag_job_wait_seconds` (first attempt only) | Counted by the worker |
| Retries | `rag_jobs_retried_total`: jobs run again after the worker stopped mid-job | Counted by the worker |
| Dropped jobs | `rag_jobs_dropped_total`: queued jobs whose record was gone. Should stay 0 | Counted by the worker |
| Ingest job logs | API and worker lines; type a job ID in the `job_id` box | Loki |

Also on `/metrics`: `rag_jobs_current_run_seconds` (how long the running job has run: catches a hung job) and `rag_jobs_queue_up` (0 when Redis cannot be read, so stale numbers do not look healthy).

Why the state comes **from Redis**, not from the worker: when the worker dies, its own metrics die with it, at the exact moment you need the queue depth. A background thread in the API reads Redis every 15 s and sets the gauges; `/metrics` only reads memory, so a slow Redis can never freeze it (or `/health`). The external worker serves its own counters on `WORKER_METRICS_PORT` (9101) and reads the same gauges too, so every query uses `max()` for gauges and `sum()` for counters.

Search one `job_id` to follow a job end to end: the API's "Ingest job queued" line (it also has the `request_id`), then the worker's "Ingest job started" and "Ingest job finished" lines (`outcome`, `attempts`, `wait_seconds`, `seconds`). Here, a job whose worker was killed mid-run: started (attempt 1), started again (attempt 2), then `done`:

![Logs of one ingest job, filtered by its job_id](docs/images/grafana-job-id.png)

### Alerts

Rules in [`monitoring/alerts.yml`](monitoring/alerts.yml). No Alertmanager yet: firing alerts show at http://localhost:9090/alerts. The thresholds are a starting point; tighten them from real data.

| Alert | Fires when | Severity |
|---|---|---|
| `MetricsTargetDown` | Prometheus cannot scrape the API or the worker for 2 min (then the alerts below go silent) | critical |
| `IngestQueueUnreadable` | The API cannot read the queue in Redis for 1 min | critical |
| `IngestWorkerDown` | No worker heartbeat for 2 min | critical |
| `IngestQueueStuck` | The oldest waiting job is older than 15 min, for 5 min. Age, not depth: 50 small files queued at once is fine | warning |
| `IngestJobHung` | The running job has run for more than 30 min | warning |
| `IngestJobsFailing` | More than 25% of jobs failed in 30 min, with at least 4 jobs | warning |

With the worker stopped, two alerts fire: `IngestWorkerDown` (no heartbeat in Redis, seen by the API) and `MetricsTargetDown` (Prometheus cannot scrape the worker):

![Prometheus alerts page with IngestWorkerDown and MetricsTargetDown firing](docs/images/prometheus-alerts.png)

### Runbook: ingest queue alerts

| You see | Likely cause | Do |
|---|---|---|
| Depth ↑, worker down (`IngestWorkerDown`) | Worker stopped or crashed | `docker compose ps worker`, read the worker logs, start it. Jobs wait safely meanwhile |
| Depth ↑, worker up and busy ~100%, duration normal (`IngestQueueStuck`) | More work than one worker can do | Not more workers (one Chroma writer). Faster ingest (bigger `EMBEDDING_BATCH_SIZE`, a faster model), or ingest off-peak |
| Current run ↑ for 30 min, no new worker logs (`IngestJobHung`) | Hung job | Restart the worker. The job goes back to the queue with `attempts + 1` |
| Retries ↑ | Worker killed mid-job (out of memory, a deploy longer than `stop_grace_period`) | Check container restarts and memory; raise the grace period if deploys cause it |
| `outcome="gave_up"` | Poison file (it crashes the parser every time) | Find the file in the [failed jobs](#failed-jobs-dead-letter-list), fix or remove it |
| `outcome="error"` ↑ (`IngestJobsFailing`) | Embedder, Chroma or disk problem | Worker logs for that `job_id`, then [retry the job](#failed-jobs-dead-letter-list) once fixed |
| Dropped jobs > 0 | Job records evicted: Redis is full | Check Redis memory; raise `maxmemory` |
| Queue readable = 0 (`IngestQueueUnreadable`) | Redis down | Ingest already answers 503; fix Redis |
| `MetricsTargetDown` | API or worker container down, or Prometheus cannot reach it | `docker compose ps`; http://localhost:9090/targets shows the error |

### Check it by breaking it

Run `docker compose --profile monitoring up -d --build` first. Last run: 2026-12-21, all five passed; the screenshots above come from that run.

| Do | Expect | Seen |
|---|---|---|
| `docker compose stop worker`, then queue 3 ingests | Queued 3, oldest wait climbs, worker down, `IngestWorkerDown` fires after 2 min | As expected, plus `MetricsTargetDown` for the worker's own target |
| `docker compose start worker` | Queued drains to 0; throughput shows 3 `done` | Drained in about 10 s; each job had waited about 3 min |
| Queue a big file, `docker compose kill worker` mid-job, start it | Retries +1, the job has `attempts: 2`, then `done` | As expected; the worker logs "Requeued jobs left unfinished" on start |
| Ingest a corrupt PDF | `outcome="error"`, dead-letter list 1 | As expected. A second try with the same file failed too. With 2 of 6 jobs failed, `IngestJobsFailing` fired too |
| `docker compose stop redis` | `rag_jobs_queue_up` 0, `IngestQueueUnreadable` fires, `/health` still answers fast | `/health` in about 5 ms, `/metrics` in about 8 ms. After the restart the dead-letter entry was still there (AOF) |

`IngestQueueStuck` (15 min) and `IngestJobHung` (30 min) take too long to fire in a quick run.

## CI

GitHub Actions runs on every push to `master` and every pull request. The [release workflow](#releases) runs the same CI before it publishes anything.

```mermaid
flowchart TD
    A["Push or pull request"] --> L["Lint and type-check<br/>ruff, pyright"]
    A --> T["Tests<br/>pytest with PostgreSQL and Redis"]
    A --> D1["Docker build (api)"]
    A --> D2["Docker build (ui)"]
    A --> D3["Docker build (admin-ui)"]
    A --> PO["Chat page and admin portal<br/>types, lint, unit and browser tests"]
    A --> TF["Terraform<br/>fmt, validate, test"]
```

All jobs run at the same time.

| Job | What it checks |
|---|---|
| **Lint and type-check** | Installs the versions in `uv.lock`, then runs `ruff check .` and `pyright` |
| **Tests** | Starts an empty PostgreSQL and Redis, creates the database users with `deploy/create-db-users.sql`, then runs `pytest`. If a database can't be reached, the tests fail instead of being skipped. Models are stand-ins: search and answer quality are not tested |
| **Chat page and admin portal** | In `web/`: the types match `docs/openapi.json` and `docs/openapi-admin.json`, type check, lint and unit tests. Then a real Chrome uses both built pages against the real APIs and PostgreSQL |
| **Docker build** | A matrix job: one job per image (`api`, `ui`, `admin-ui`), each running `docker build`. The two web images also check their Caddy configuration with a server's settings. `fail-fast: false`, so one failing image doesn't cancel the others |
| **Terraform** | In `infra/`: `terraform fmt -check`, `validate` and `test`. It checks the code only: no state, no AWS login. If it fails on formatting, run `terraform fmt` in `infra/` and commit |

- **CPU-only torch:** the default Linux build of torch pulls several GB of CUDA libraries that CI doesn't need.
- **Locked:** CI installs the versions in `uv.lock`, like the API image. To upgrade a dependency, run `uv lock --upgrade-package <name>` and commit the file.

  After an upgrade of `transformers`, `sentence-transformers` or `torch`, also compare search before and after with `tools/evaluate.py`, and set `EMBEDDING_CACHE_TTL_SECONDS=0` for both runs. Otherwise the second run reads the old vectors from Redis.
- **npm:** `web/package-lock.json` pins every package with its checksum, and CI installs with `npm ci`.
- **Pinned actions:** every GitHub Action is pinned to a commit, because a tag like `v7` can be moved to other code. Dependabot proposes newer versions once a week.
- **Complexity ratchet:** ruff fails on any function more complex than `max-complexity` in `pyproject.toml`. Lower it as functions get split; never raise it.

The Trivy scan of the images is a separate workflow, [`image-scan.yml`](.github/workflows/image-scan.yml). It runs every Monday and by hand (**Actions → Image scan → Run workflow**). It looks for known vulnerabilities (CVEs) in the images and **fails** on a CRITICAL or HIGH one that has a fix; the job log shows which. It doesn't block pull requests or releases. To accept a finding, add its ID to a `.trivyignore` file with the reason.

## Releases

Pushing a version tag (`v0.2.0`) runs `.github/workflows/release.yml`. It publishes the Docker images, creates a GitHub Release and deploys to AWS, but only if CI passes, including the tests.

```mermaid
flowchart TD
    A["Push tag v0.2.0"] --> C["CI<br/>lint, tests, Docker build, Terraform"]
    A --> V["Version check<br/>tag on master, matches pyproject.toml"]
    C --> P["Publish images<br/>api, ui and admin-ui to GHCR"]
    V --> P
    P --> R["GitHub Release<br/>notes from commits and PRs"]
    P --> S["Deploy the chat server"]
    S --> M["Deploy the admin server"]
```

| Job | What it does |
|---|---|
| **CI** | Reuses `ci.yml` (lint, type-check, tests, Docker build, Terraform), so a release passes the same checks as a pull request |
| **Version check** | Fails if the tagged commit is not on `master`, or if the tag (`v0.2.0`) does not match `version` in `pyproject.toml` (`0.2.0`). Publish, release and deploy all wait for it, so a tag on an unmerged branch ships nothing |
| **Publish images** | Builds the `api`, `ui` and `admin-ui` images and pushes them to GitHub Container Registry (GHCR) |
| **GitHub Release** | Creates the release with notes generated from merged PRs and commits |
| **Deploy** | Logs in to AWS with OIDC and tells the chat server, then the admin server, to run the new images (see [Deploy to AWS](#deploy-to-aws)). If the chat server fails, the admin server is not touched |

### Make a release

Versions follow [SemVer](https://semver.org): `MAJOR.MINOR.PATCH`. Merge your work into `master` first: the release refuses tags on other branches. On `master`, bump the version, commit, then push a tag:

```powershell
uv version 0.3.0
git add pyproject.toml uv.lock
git commit -m "chore: release v0.3.0"
git push
git tag -a v0.3.0 -m "v0.3.0"
git push origin v0.3.0
```

- **`uv version`** updates `pyproject.toml` and `uv.lock` together. If you edit `pyproject.toml` by hand, run `uv lock` too: `uv.lock` also stores the project version, and CI fails with `The lockfile at uv.lock needs to be updated`.
- **No pre-releases:** only a tag like `v0.3.0` starts a release. `v0.3.0rc1` or `v0.3.0-rc.1` starts nothing, because every release is deployed.
- **No secrets to set up:** publishing uses the built-in `GITHUB_TOKEN`, and the deploy uses OIDC, so no AWS key is stored in GitHub. Only the jobs that publish get write access. The deploy needs four repository variables (see [Deploy to AWS](#deploy-to-aws)).
- **A release failed?** Nothing is published until CI and the version check pass. Fix the problem, then move the tag:

  ```powershell
  git push --delete origin v0.3.0
  git tag -d v0.3.0
  git tag -a v0.3.0 -m "v0.3.0"
  git push origin v0.3.0
  ```

  Only do this for a release that failed. Once images are published, never reuse a version: release `v0.3.1` instead.

### Docker images

Each release pushes three images, each with two tags:

| Image | Tags |
|---|---|
| `ghcr.io/khanhdoan-2809/local-agentic-rag-api` | `v0.3.0`, `latest` |
| `ghcr.io/khanhdoan-2809/local-agentic-rag-ui` | `v0.3.0`, `latest` |
| `ghcr.io/khanhdoan-2809/local-agentic-rag-admin-ui` | `v0.3.0`, `latest` |

```powershell
docker pull ghcr.io/khanhdoan-2809/local-agentic-rag-api:v0.3.0
```

- **Use the version tag to deploy, not `latest`.** A version tag always points to the same image, so you know what is running, and a rollback just means using the previous tag. `latest` moves with every release.
- **Visibility:** a new GHCR package can start out private. If `docker pull` says `denied`, open the package on GitHub (profile → **Packages**) → **Package settings** and change its visibility. This is needed once per image.
- The images do not include the Hugging Face models: they download on first start into the `hf-cache` volume.
- **API image layers:** the [Dockerfile](Dockerfile) installs CPU-only torch, then the other dependencies at the `uv.lock` versions, then copies the code last (found through `PYTHONPATH`, no `pip install -e .`). A code change rebuilds only the last layer. uv is mounted only while installing and `torch/test` is removed, so the compressed image is about 418 MB.

## Deploy to AWS

Two EC2 servers and a PostgreSQL database on RDS. Terraform creates them, and every release tag deploys to both servers.

> **Not live yet.** The code, the Compose files and the deploy script are ready and were tried locally. Nothing of it was applied to AWS: the server still runs an older version without logins. The steps below take it there. **From step 1 until step 5 is done, nobody can chat.**

```mermaid
flowchart TD
    B["Browser"] -->|"HTTPS"| P["Chat server<br/>Caddy, chat page, API, Redis"]
    AB["Admin's browser<br/>allowed addresses only"] -->|"HTTPS"| M["Admin server<br/>Caddy with the portal, admin API"]
    P --> D[("PostgreSQL on RDS<br/>closed to the internet")]
    M --> D
    P -.->|"instance role"| BR["Amazon Bedrock"]
    T["Release workflow"] -->|"OIDC, then SSM"| P
    T -->|"OIDC, then SSM"| M
```

> **Chat:** the server sets `LLM_PROVIDER=bedrock`, so chat runs on Amazon Bedrock with the server's instance role. Locally the default is still Ollama.

### What Terraform creates

All files are in `infra/`, one file per kind of resource:

| File | Creates |
|---|---|
| `ec2.tf` | The chat server: Amazon Linux 2023, `t3a.medium` (2 vCPU, 4 GB), 30 GB disk, a 4 GB swap file, Docker + Compose (pinned version) installed at first boot |
| `iam.tf` | The chat server's role: call **one** Bedrock model (`bedrock:InvokeModel` on `bedrock_model_id` only) and accept SSM commands |
| `network.tf` | The chat server's security group: ports 80 and 443 are open to everyone, nothing else is |
| `admin.tf` | The admin server (`t3a.micro`), open only to `my_ip` and `admin_allowed_ips`. Its role may accept SSM commands and write **one** DNS record, for its certificate. Also a fixed IP address for each server |
| `rds.tf` | The accounts database: PostgreSQL 17, encrypted, backed up for 7 days, reachable only from the two servers |
| `tests/` | `terraform test`: checks the database settings, the open ports, the DNS rights and the GitHub login rule against a fake AWS |
| `github_oidc.tf` | The `rag-github-deploy` role. Only `v*` tags of this repo can use it, and only to send commands to the chat and admin servers. It uses the account's GitHub OIDC provider, which it reads but does not create: an account has only one, shared by all projects |
| `variables.tf`, `outputs.tf`, `versions.tf` | Inputs, outputs, the Terraform and provider versions (`~> 6.0`), and where the state lives (S3) |
| `.terraform.lock.hcl` | The exact provider version and its checksums, like `uv.lock`. Committed. `terraform init -upgrade` moves it to a newer 6.x |

- **No AWS keys anywhere:** the servers use their instance roles, and GitHub Actions trades its OIDC token for credentials that last about an hour.
- **No SSH:** commands reach the servers through AWS Systems Manager (SSM), so port 22 stays closed.
- `http_put_response_hop_limit = 2` lets the containers on the chat server use the server's role. On the admin server it is 1: only a container on the host's own network can, which is Caddy, for the certificate.
- **The servers are not rebuilt by surprise:** `ec2.tf` and `admin.tf` ignore changes to `ami` and `user_data`. A new Amazon Linux image would otherwise replace the server (and its data), and a `user_data` edit would stop and start it, which means downtime. So a `user_data` edit (for example a new Compose version) only reaches a **new** server. On the running one, make the same change by hand in an SSM session.

### 1. Create the AWS resources

Requirements: [Terraform](https://developer.hashicorp.com/terraform/install), the AWS CLI (`aws configure`) and the [Session Manager plugin](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html). In the Bedrock console, enable access to the model you want to use.

**A domain.** Passwords need HTTPS, and a certificate needs a name. Buy a domain and host its DNS in Route 53 (a *hosted zone*). You need two names in it, for example `chat.example.com` and `admin.example.com`.

The account also needs the GitHub OIDC provider. Check with `aws iam list-open-id-connect-providers`. If there is no `token.actions.githubusercontent.com` in the list, create it once:

```powershell
aws iam create-open-id-connect-provider --url https://token.actions.githubusercontent.com --client-id-list sts.amazonaws.com
```

The Terraform state lives in an S3 bucket (see `backend "s3"` in `infra/versions.tf`). Terraform cannot keep its state in a bucket it creates itself, so the bucket is created once by hand. Bucket names are global: if you use your own AWS account, pick a new name and put it in `versions.tf` too.

```powershell
aws s3api create-bucket --bucket khanhdoan-2809-rag-tfstate --region us-east-1
aws s3api put-bucket-versioning --bucket khanhdoan-2809-rag-tfstate --versioning-configuration Status=Enabled
```

New buckets are private and encrypted by default. Versioning keeps every old version of the state, so a bad write can be undone.

Create `infra/terraform.tfvars` (git-ignored):

```hcl
my_ip             = "1.2.3.4/32"          # your public IP: it may open the portal
admin_allowed_ips = []                    # other admins' addresses
admin_host        = "admin.example.com"
route53_zone_id   = "Z0123456789ABC"      # aws route53 list-hosted-zones
```

If you deploy from your own fork, set `github_repo` there too, and change the expected value in `infra/tests/main.tftest.hcl`. GitHub puts ID numbers in the login name (`owner@id/repo@id`). This command shows yours, after `repo:`:

```powershell
gh api repos/<owner>/<repo>/actions/oidc/customization/sub --jq .sub_claim_prefix
```

Then:

```powershell
cd infra
terraform init
terraform plan     # it must not destroy or replace anything
terraform apply
terraform output
```

The apply starts the monthly [cost](#cost) and closes ports 8000 and 8501 on the chat server, so that no password ever travels over plain HTTP. The chat server also gets a new, fixed address.

In Route 53, add one `A` record for each name: `chat.` to `public_ip` and `admin.` to `admin_public_ip` from the output.

The Terraform state is in S3 (`local-agentic-rag/terraform.tfstate`), so it survives a lost laptop, and any machine with access to the account can run Terraform. `use_lockfile = true` puts a lock file next to it while a command runs, so two `apply` runs cannot change things at the same time. Do not delete the bucket while the resources exist: Terraform needs the state to change or destroy them.

### 2. Create the database users and tables

The database is closed to the internet, so do this from the admin server. You need the master password: in the AWS console, open **Secrets Manager**, then the secret named in `db_master_secret_arn` (`terraform output`), then **Retrieve secret value**.

```powershell
aws ssm start-session --region ap-southeast-1 --target <admin_instance_id>
```

```bash
sudo -i
mkdir -p /root/setup && cd /root/setup
RAW=https://raw.githubusercontent.com/khanhdoan-2809/local-agentic-rag/master/deploy
curl -fsSL -O $RAW/create-db-users.sql -O $RAW/create-tables.sql
curl -fsSL -o rds.pem https://truststore.pki.rds.amazonaws.com/ap-southeast-1/ap-southeast-1-bundle.pem

DB=<db_address>
export RAG_OWNER_PASSWORD=$(openssl rand -hex 24) RAG_ADMIN_PASSWORD=$(openssl rand -hex 24) RAG_CHAT_PASSWORD=$(openssl rand -hex 24)
echo "owner $RAG_OWNER_PASSWORD  admin $RAG_ADMIN_PASSWORD  chat $RAG_CHAT_PASSWORD"

sql() { docker run --rm -it -v /root/setup:/sql:ro -e RAG_OWNER_PASSWORD -e RAG_ADMIN_PASSWORD -e RAG_CHAT_PASSWORD \
  postgres:17 psql "host=$DB dbname=rag user=$1 sslmode=verify-full sslrootcert=/sql/rds.pem" -v ON_ERROR_STOP=1 "${@:2}"; }

sql rag_master -f /sql/create-db-users.sql    # asks for the master password
sql rag_owner -f /sql/create-tables.sql       # asks for the owner password
```

Save the three passwords in your password manager. The owner's password stays off both servers: it can change every table and right.

### 3. Set up the servers

Secrets go straight onto each server: never into git, Terraform or GitHub. Each server gets its **own** `JWT_SECRET`.

On the admin server, in the same session:

```bash
cat > /opt/rag/.env <<EOF
DATABASE_URL=postgresql://rag_admin:$RAG_ADMIN_PASSWORD@$DB:5432/rag?sslmode=verify-full&sslrootcert=/etc/ssl/rds.pem
JWT_SECRET=$(openssl rand -hex 32)
ADMIN_HOST=admin.example.com
ROUTE53_ZONE_ID=<route53_zone_id>
EOF
chmod 600 /opt/rag/.env
```

On the chat server (`<instance_id>`), after `sudo -i`:

```bash
cat > /opt/rag/.env <<EOF
CHAT_HOST=chat.example.com
DATABASE_URL=postgresql://rag_chat:<chat password>@<db_address>:5432/rag?sslmode=verify-full&sslrootcert=/etc/ssl/rds.pem
JWT_SECRET=$(openssl rand -hex 32)
RATE_LIMIT_PER_MINUTE=10
LLM_PROVIDER=bedrock
AWS_REGION=ap-southeast-1
BEDROCK_MODEL_ID=apac.amazon.nova-micro-v1:0
EOF
chmod 600 /opt/rag/.env
mkdir -p /opt/rag/documents
curl -fsSL -o /opt/rag/documents/sample_loan_policy.md \
  https://raw.githubusercontent.com/khanhdoan-2809/local-agentic-rag/master/data/documents/sample_loan_policy.md
```

- **`sslmode=verify-full`** makes the app check that it really talks to the RDS server. The API image has the AWS certificates it needs for that.
- **The last three settings** send chat to Bedrock. Without them the server falls back to Ollama, which does not run there. `BEDROCK_MODEL_ID` must be a model you enabled in the Bedrock console, in that region, and the same as `bedrock_model_id` in Terraform: the server's role may call that one model only. To switch models, change both, then `terraform apply`.

### 4. Connect GitHub to AWS

In GitHub: **Settings → Secrets and variables → Actions → Variables**, add:

| Variable | Value |
|---|---|
| `AWS_DEPLOY_ROLE_ARN` | `terraform output deploy_role_arn` |
| `AWS_REGION` | `ap-southeast-1` |
| `EC2_INSTANCE_ID` | `terraform output instance_id` |
| `ADMIN_INSTANCE_ID` | `terraform output admin_instance_id` |

These are variables, not secrets: none of them gives access on its own.

### 5. Deploy

[Make a release](#make-a-release). The first release also creates the `admin-ui` package in GHCR, which may start private: the admin server then fails with `denied`. Make it public (see [Docker images](#docker-images)) and re-run the **Deploy** job.

After the images are published, that job logs in to AWS with OIDC and runs [`deploy/deploy.sh`](deploy/deploy.sh) through SSM, first on the chat server, then on the admin server:

```mermaid
flowchart TD
    A["Download the Compose file of this tag<br/>and check it"] --> B["Pull the images"]
    B --> C["Chat server: turn on Redis AOF<br/>does nothing once it is on"]
    C --> D["Swap the Compose file<br/>until here, nothing changed for users"]
    D --> E["Start the API, wait until healthy<br/>then the rest"]
    E -->|"healthy"| F["Keep it as the last good release<br/>delete old images"]
    E -->|"not healthy"| G["Start the last good release again<br/>the job fails"]
```

- **The interruption:** chat fails while the API restarts, longer if a chat or an ingest is still running. The page itself is away for a few seconds, and users log in again.
- **Healthy means `/health`:** the process answers. A release that starts but can't chat is not noticed. Ask a question after each release.
- **Only one deploy runs at a time:** the next one waits. A server stops a deploy after 30 minutes.
- **The workflow log shows only the status**, because anyone can read it. For the reason, run `docker compose logs` in `/opt/rag` on the server.
- `deploy/compose.prod.yml` (chat) and `deploy/compose.admin.yml` (admin) are the Compose files of the servers. The files in git need `IMAGE_TAG`; the one on the server names its version, so `docker compose up -d` there by hand keeps that version. Chroma, the Hugging Face models, Redis and the certificates live in Docker volumes, so a deploy replaces the containers but keeps the data.
- **Certificates** come from Let's Encrypt and renew themselves. The chat server proves its name over HTTP. The admin server is closed to the internet, so it proves its name with a DNS record.

**Go back to an older version:** open the **Release** run of that tag in GitHub Actions and re-run its `deploy` job. It pulls the images again if they were deleted. GitHub allows re-runs for 30 days. It doesn't bring back `.env`, the index or the database.

### 6. Add the first admin

On the admin server, after the first release. Choose a password of at least 15 characters:

```bash
cd /opt/rag
docker compose exec admin-api python -c "from getpass import getpass; from rag_shared.auth.passwords import hash_password; print(hash_password(getpass()))"
```

Then log in as `rag_owner`, with the `sql` function from step 2 (`sql rag_owner`), and add the account. Write the email in lowercase:

```sql
INSERT INTO users (id, email, password_hash, role)
VALUES (gen_random_uuid(), 'you@example.com', '<the hash>', 'admin');
```

Log in at `https://admin.example.com` and add the other accounts there. Then log in to the chat page as an admin and click **Nạp tài liệu** once to index the documents. At last, delete `/root/setup`.

### 7. Check it

- `http://` leads to `https://` on both names, and `http://<public_ip>:8000` and `:8501` don't answer.
- The portal doesn't open from another network, such as your phone's.
- Under **Users → your account**, the chat login and the portal login both show your own public address.
- **Try a backup once,** before you need one. Restore it into a second database, log in there as `rag_owner` and count the users. Then delete the copy, because it costs as much as the original:

  ```powershell
  aws rds restore-db-instance-to-point-in-time --region ap-southeast-1 --source-db-instance-identifier rag-accounts --target-db-instance-identifier rag-accounts-test --use-latest-restorable-time --db-subnet-group-name rag-accounts --vpc-security-group-ids <security group of rag-accounts> --no-publicly-accessible
  aws rds delete-db-instance --region ap-southeast-1 --db-instance-identifier rag-accounts-test --skip-final-snapshot --delete-automated-backups
  ```

### The API of the chat server

Port 8000 is open only on the server itself. For `/ready`, `/metrics` or an ingest by script, open a tunnel and use `http://localhost:18000`:

```powershell
aws ssm start-session --region ap-southeast-1 --target <instance_id> --document-name AWS-StartPortForwardingSession --parameters "portNumber=8000,localPortNumber=18000"
```

The server runs the ingest worker as a thread inside the API (`INGEST_WORKER=thread`, the default).

### Troubleshooting

| Symptom | Cause |
|---|---|
| `Not authorized to perform sts:AssumeRoleWithWebIdentity` | The run is not from a `v*` tag, the job lost `id-token: write`, `github_repo` in Terraform is not the name GitHub sends (see [step 1](#1-create-the-aws-resources)), or that change was not applied yet |
| `terraform plan` fails on `data.aws_iam_openid_connect_provider.github` | The account has no GitHub OIDC provider yet: create it once (see [step 1](#1-create-the-aws-resources)) |
| `start-session`: target not connected | The server is still booting (wait ~2 minutes) |
| `denied` when the server pulls an image | A GHCR package is still private. `admin-ui` is a new one |
| Chat fails with `ValidationException`: `Access to Bedrock models is not allowed for this account` | Your account's Bedrock quota is 0. Check: `aws service-quotas list-service-quotas --service-code bedrock --region ap-southeast-1` (look for "Cross-region model inference requests per minute for Amazon Nova Micro"). It cannot be raised in the console: open an AWS Support case (Account and billing, free on every plan) and ask for Bedrock on-demand access |
| Chat fails with `AccessDeniedException` | `BEDROCK_MODEL_ID` in `/opt/rag/.env` is not the same as `bedrock_model_id` in Terraform, or the model is not enabled in the Bedrock console |
| `Another deploy is running` | An earlier deploy still runs on that server. Wait, then re-run the job |
| `required variable CHAT_HOST is missing` (or `ADMIN_HOST`, `ROUTE53_ZONE_ID`) | The server's `.env` lacks it. Nothing was changed |
| The portal doesn't open at all | Your address changed: update `my_ip` in `terraform.tfvars`, then `terraform apply` |
| The browser warns about the certificate | `docker compose logs ui` (chat) or `admin-ui` (admin). Usual causes: the `A` record is missing or new, or `admin_host` and `route53_zone_id` in Terraform are not the same as in the server's `.env` |
| The login answers 403 `origin_not_allowed` | `CHAT_HOST` (or `ADMIN_HOST` for the portal) is not the name in the address bar |

### Cost

Everything runs in Singapore (`ap-southeast-1`). The defaults are the cheapest that work there. On-demand prices from the AWS pricing API, December 2026:

| Item | Default | Price | Alternative |
|---|---|---|---|
| Server | `t3a.medium`: 2 vCPU, 4 GB | $0.0472/hour, about **$34/month** running all the time | `t3a.large` (8 GB, ~$69) or `t3.large` (~$77) if 4 GB is too tight |
| Disk | 30 GB gp3 | about $2.88/month | |
| Public IPv4 address | one per server | about $3.65/month each | |
| Admin server | `t3a.micro`: 2 vCPU, 1 GB, 10 GB disk | about $10/month | `t3a.small` (2 GB) costs about $8.60 more, if 1 GB is too tight |
| Accounts database | RDS `db.t4g.micro`, 20 GB, one secret | about $21/month | |
| Domain | One Route 53 hosted zone | $0.50/month, plus the yearly price of the name | |
| Chat model | Nova Micro, through the APAC cross-region profile `apac.amazon.nova-micro-v1:0` | $0.047 per 1M input tokens, $0.188 per 1M output | Nova Lite: $0.081 / $0.324 |

- **The servers and the database are the bill.** One question costs a fraction of a cent on Nova Micro, so even thousands of questions cost less than a day of the chat server.
- **Cross-region profile:** Singapore has no on-demand Nova, so calls go through the APAC profile, which may run them in another APAC region (Tokyo, Seoul, Osaka, Mumbai, Sydney or Singapore). The price is Singapore's. The server's IAM policy allows the profile and Nova Micro in those regions, nothing else.
- **The state bucket stays in `us-east-1`:** only Terraform reads it, so its region does not matter.
- **4 GB is tight.** The API needs about 3 GB for the embedding model and reranker, so the server gets a 4 GB swap file. If answers become slow or containers restart, set `instance_type = "t3a.large"` in `terraform.tfvars` and run `terraform apply` (the server restarts and keeps its disk).
- **No surprise CPU bill:** `cpu_credits = "standard"` makes the server slow down when its CPU credits run out, instead of charging for extra CPU.
- **Cheaper still:** stop the server when you do not use it (`aws ec2 stop-instances`); you then pay only for the disk and the fixed IP address. ARM `t4g` instances are about 10% cheaper, but the images are built for x86 only.

To remove everything:

```powershell
cd infra
terraform destroy
```

Once the database exists, Terraform refuses this, so the accounts cannot be deleted by accident. First remove `prevent_destroy` and set `deletion_protection = false` in `infra/rds.tf`, then run `terraform apply`.

`terraform destroy` keeps the state bucket, because Terraform did not create it. It holds only small state files, so it costs almost nothing. Delete it in the S3 console (empty it first) only once you are sure you will not use Terraform here again.

## User accounts database

PostgreSQL holds the user accounts, their logins, the audit log and the usage of each user. With `DATABASE_URL`, `JWT_SECRET` is required. Without `DATABASE_URL` nobody can log in: every route that needs a login answers 503, and `/ready` is 503 with `"database": "off"`.

You create the tables and the rights by hand, as `rag_owner`, with [`deploy/create-tables.sql`](deploy/create-tables.sql): the code never does. It must match `rag_shared/db/models.py`, which `tests/test_create_tables.py` checks. Locally, **before** you start a new version of the containers:

```powershell
docker compose up -d postgres
Get-Content deploy/create-tables.sql -Raw | docker compose exec -T postgres psql -U rag_owner -d rag -v ON_ERROR_STOP=1
```

You can run it again at any time. It adds missing tables, columns and rights and keeps your data. It never changes a column that exists: for that, write an `ALTER TABLE`.

Then add the first admin. This asks for a password (at least 15 characters) and prints its hash:

```powershell
uv run --no-sync python -c "from getpass import getpass; from rag_shared.auth.passwords import hash_password; print(hash_password(getpass()))"
docker compose exec postgres psql -U rag_owner -d rag
```

```sql
INSERT INTO users (id, email, password_hash, role)
VALUES (gen_random_uuid(), 'you@example.com', '<the hash>', 'admin');
```

| Table | Holds |
|---|---|
| `users` | Accounts: email, name, role, Argon2id password hash, failed logins and locks |
| `auth_sessions` | Logins: app (chat or portal), address, browser, last use, and why it ended |
| `refresh_tokens`, `password_reset_tokens` | Only the hashes of the tokens and one-time codes |
| `audit_logs` | What admins did. Never a password, hash or token |
| `usage_events` | One row per chat: model, outcome, cache hit, LLM calls, tokens. Never the question or the answer |
| `paused_questions` | Only with `ASK_USER=true`: questions that [wait for a reply](#questions-back-to-the-user). The one table with chat text, for `SESSION_TTL_SECONDS` |

Each part of the app logs in as its own database user:

| User | Used by | May |
|---|---|---|
| `rag_owner` | You, by hand | Everything: it owns the tables |
| `rag_admin` | The [admin API](#admin-api) and `local-rag-admin` | Read, add and change `users`; manage logins and one-time codes; read and add to `audit_logs`; read `usage_events` |
| `rag_chat` | The chat API | Read `users` and note logins and failures there; manage logins; add to `audit_logs` and `usage_events`, but not read them; everything in `paused_questions`, which `rag_admin` can't read |

- **Nobody but `rag_owner` can change or delete an audit row.**
- **`rag_chat` can't write a role or a password.** For passwords it may call two functions in the database, which check the request themselves. `use_password_token` needs a valid one-time code. `change_user_password` needs the current password's hash, and only works for role `user`. So someone who takes over the chat server could change the password of a normal user, but never an admin's. They could still write a login of their own into the database: that opens the portal only from an allowed IP address.
- [`deploy/create-db-users.sql`](deploy/create-db-users.sql) creates these users when the local PostgreSQL volume is empty.
- **A change to the tables must also work with the previous release,** because the two servers are updated one after the other. Run the new `create-tables.sql` before the release.
- **Usage:** a chat that fails is recorded too. If the row can't be written, the chat still gets its answer, and the log has a warning. Token counts are missing when the model doesn't report them, and the portal shows how many chats that is.

## Project structure

One repository, two projects, and the code they share:

| Project | Package | For | Start its API |
|---|---|---|---|
| **User** | `rag_assistant`, and the chat page in `web/chat/` | Everyone who chats | `uvicorn rag_assistant.api:app --port 8000` |
| **Admin** | `rag_admin`, and the portal in `web/admin/` | Admins | `uvicorn rag_admin.api:app --port 8001` |
| Shared | `rag_shared` | Both projects | |

The two projects never import each other. Code that both need goes in `rag_shared`, which imports neither of them. `tests/test_architecture.py` checks this. They are installed together and run from the same Docker image.

```text
src/rag_admin/      # ADMIN project
├── api/            # The admin API: the portal's login, users, audit log, usage
├── users.py        # Accounts: list, create, change, one-time codes
├── sessions.py     # The logins of a user
├── audit_logs.py   # Read the audit log
├── usage.py        # Chat usage per day
├── cli.py          # local-rag-admin commands (auth cleanup)
└── config.py       # Its settings from .env
src/rag_assistant/  # USER project
├── api/            # The chat API: routes, request and response bodies
├── application.py  # Builds and wires every component once
├── worker.py       # Starts the ingest worker as its own process
├── usage.py        # Counts LLM calls and tokens per chat, writes usage_events
├── config.py       # Its settings from .env
├── models.py       # Data types (chunks, sources, results)
├── interfaces.py   # Protocols: ChatClient, Embedder, Reranker, DocumentStore, Retriever, SessionStore
├── evaluation.py   # Retrieval eval (Hit@K, Recall@K, MRR), comparing runs
├── answer_evaluation.py  # Answer eval: key facts, citations, which part failed, comparing runs
├── ingestion/      # Load files, chunk, embed, store
├── retrieval/      # Embeddings, ChromaDB, BM25, rerank, hybrid search, index sync between processes
├── agent/          # Agent loop (a LangGraph graph), prompts, citation checks, tool calling, Ollama client, chat memory in Redis, small talk, paused questions
├── cache/          # Caching in Redis
├── jobs/           # Ingest job queue in Redis, dead-letter list, the ingest worker, queue stats sampler
└── security/       # Rate limiting, concurrent-chat limit
src/rag_shared/     # Used by both
├── api/            # Error format, API versions, login bodies, the pages' login cookie, request logging, the client's address
├── auth/           # Login: passwords, access and refresh tokens, sessions, login lock, roles
├── db/             # PostgreSQL: connection pool, tables, writing the audit log
├── observability/  # Request IDs, JSON logs, timings, deadline, metrics
├── config.py       # Reads .env; the settings both read the same way
├── rate_limit.py   # Requests per minute, counted in memory
└── interfaces.py   # Protocol: Cache
web/                # The two pages: React apps, their tests, and Caddy, which serves them (one Dockerfile, two images)
├── chat/           # The chat page
├── admin/          # The admin portal
└── shared/         # Login, API client, components, colours and the web server's rules, for both
tools/              # Dev tools: chroma_browser.py (index browser), evaluate.py (retrieval eval), evaluate_answers.py (answer eval), load_test.py, stub_server.py, export_openapi.py
docs/openapi*.json  # The API contracts: chat and admin (generated, checked by a test)
docs/adr/           # Why we decided things
data/
├── documents/      # Your files
├── evaluation/     # Test questions, and the baselines of both evals
└── chroma/         # Local vector database
monitoring/         # Prometheus (+ alerts.yml), Loki, Alloy and Grafana configs + dashboard
infra/              # Terraform: EC2 server, IAM roles, security group, GitHub OIDC, admin server, RDS
deploy/             # compose.prod.yml and compose.admin.yml: what the servers run; deploy.sh: installs a release; *.sql: database users, tables and rights
docs/images/        # Screenshots for this README
```

## Good to know

- Models download once (when the API or the worker first needs them), then run locally.
- If you change the embedding model, use a new `CHROMA_COLLECTION` and re-ingest.
- Chat history is in Redis: kept across restarts, deleted after `SESSION_TTL_SECONDS` unused. The BM25 index is rebuilt from Chroma at startup and after every ingest.
- `tools/evaluate.py` measures retrieval (Hit@K, Recall@K, MRR), not answer correctness. A hit means a retrieved chunk contains the labelled quote, not just that the file is right. Each of the 35 scored questions is worth 3 points, so don't trust small changes.
- `tools/evaluate_answers.py` asks the real chat model all 39 questions and checks the key facts, the citations and the "not found" answers. For every failure it says whether search missed the passage (`retrieval`) or the model used it wrongly (`generation`). It can't see a wrong sentence next to a right one: read the answers too. Results: [docs/plans/rag-evaluation.md](docs/plans/rag-evaluation.md#11-first-answer-run-phase-2-2026-12-30).
- `tools/compare_chunking.py` compares chunking settings, each in its own temporary index. Results: [docs/plans/rag-evaluation.md](docs/plans/rag-evaluation.md#10-chunking-results-2026-12-24).
- The sample loan and API documents are fictional.
- CI (GitHub Actions) runs lint, type-check, `pytest`, the portal's tests, Docker builds and Terraform checks: see [CI](#ci).
- A version tag publishes Docker images to GHCR and creates a GitHub Release: see [Releases](#releases).
- The same tag deploys to two EC2 servers created with Terraform: see [Deploy to AWS](#deploy-to-aws).
