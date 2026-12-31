# Auth design for local-agentic-rag (FastAPI RAG backend)

> **Update 2026-12-26 (draft):** the [admin portal plan](admin-portal-implementation-plan.md) builds on this design. Its [section 3](admin-portal-implementation-plan.md#3-changes-to-authmd) changes some decisions here (**PostgreSQL on its own host instead of SQLite, a separate server and API for admins**, audit table, browser login, setup tokens, the ingest path), and its section 11 sets the build order. Where the two disagree, that plan wins. Ignore the SQLite-only details below: the PRAGMAs, WAL, the `sqlite:///` URL, `app.db` and the temporary SQLite test database. The `app-data` volume is still needed for uploads (phase 7), and `psycopg` joins the dependencies.

## Context

The API is protected by static API keys from `.env` (`API_KEYS=name:key,...`). There are no user accounts. Every key can do everything, including ingesting the whole corpus. Auth turns off when `API_KEYS` is empty. The Streamlit UI shares **one** key for all of its browser users. Retrieval, the answer cache and the index have no idea who owns what.

**Goal:** give every person their own account, with roles. Each user keeps private documents, chats and jobs that nobody else can reach, through any path: endpoints, vector search, BM25, the answer cache, background jobs, or prompt injection. The admin-managed shared corpus stays searchable by everyone.

**Scope:** backend APIs only. The UI and the current API-key code are ignored; the API-key code gets replaced. Nothing is implemented until this plan is approved. Implementation goes on branch `feat/auth`, which today sits at the same commit as `master`.

### Decisions you made (2026-12-22)

| Question | Answer |
|---|---|
| Document model | **Shared + private.** The shared corpus is managed by admins and everyone can search it. Users can also upload private documents that only they can search, change or delete. |
| Account creation | **Admins create users.** No public signup. The first admin is added by hand in the database. |
| Password reset | **Admin-issued reset token.** It is single-use, lasts 30 minutes and is handed over out of band. No email infrastructure. |
| Admin reach | **No content access.** Admins manage accounts, roles, the shared corpus and jobs. They cannot read or search anyone's private documents or chats. |

### Assumptions (please confirm or correct when you approve)

- **A1** One organization, so no tenants or teams. The isolation unit is the user, and the design leaves room for a `tenant_id` later.
- **A2** All clients are first-party: the UI server, the CLI and scripts. No third-party apps, so we don't run an OAuth2 authorization server.
- **A3** Tokens come back in the JSON body, not in cookies. That fits an API-only backend. A future browser SPA would need a BFF, or HttpOnly cookies plus CSRF protection.
- **A4** HTTPS will be in front of the API before real production use (Module 9). Until then, bearer tokens travel in clear text. **This blocks production.**
- **A5** API keys are removed completely: no machine keys in v1. The UI and `tools/load_test.py` must switch to logging in. The UI work is out of scope here.
- **A6** Uploads are PDF/DOCX/TXT/MD (the existing loaders), up to 20 MB each and 100 documents per user. Both limits are configurable.
- **A7** SQLite is acceptable for the single-EC2 deployment. Moving to Postgres later only means changing `DATABASE_URL`.
- **A8** Chat history stays in Redis with its 24 h TTL. Conversations stay short-lived, so there is no conversation table.

---

## 1. Current architecture (confirmed by reading the code)

| Area | What exists | File |
|---|---|---|
| API | One FastAPI app. Sync `def` endpoints run in the 40-thread pool. Auth is `Depends(authenticate)` / `require_client`. Endpoints: `/health`, `/ready`, `/metrics`, `POST /api/ingest` (202 + job), `GET /api/jobs/{id}`, `POST /api/chat` | `src/rag_assistant/api/` (`main.py`, `dependencies.py`, `routes/`) |
| Wiring | `Application`, the composition root, built once (`lru_cache`) | `application.py` |
| Relational DB | **None**. No SQLAlchemy, no users table | — |
| Vector DB | Embedded Chroma 1.5.9, **one collection**. Chunk metadata: `source, page, chunk_index, title`. One writer: the ingest worker | `retrieval/store.py` |
| Keyword search | BM25 over an in-memory snapshot of **all** chunks in every process | `retrieval/hybrid.py`, `bm25.py` |
| Documents | Files in `data/documents`, mounted **read-only**. Ingest is path-based. **No upload endpoint** | `ingestion/pipeline.py` |
| Chunk IDs | `hash(source, page, chunk_index, text)`, with no owner in it | `ingestion/chunking.py:_stable_id` |
| Chat history | Redis list `rag:session:{client}:{session_id}`. The client may pass `session_id` (≤100 chars) | `agent/redis_memory.py`, `api/routes/chat.py` |
| Answer cache | Redis. The key is question + global `index_version` + model + prompt, **shared by all clients** | `agent/rag_agent.py:_answer_cache_key` |
| Jobs | Redis queue. `Job.client` holds the submitter. GET answers 404 for another client's job (good). One worker | `jobs/queue.py`, `jobs/worker.py` |
| Security | API keys compared with `hmac.compare_digest` (good). Fixed-window rate limit per client in Redis that fails open. Concurrent-chat bulkhead | `security/*` |
| Agent | One tool, `search_documents(query)`. The system prompt treats documents as untrusted. Cited IDs must come from retrieved evidence | `agent/rag_agent.py` |

**Who owns what, once this design is in place:**

| Resource | Owner | Notes |
|---|---|---|
| Users, sessions, refresh/reset tokens | the user | Admins manage accounts, not content |
| Private documents, their chunks and files | the user | New |
| Shared corpus (`data/documents`) and its chunks | `shared` (admins manage it) | Everyone can search it |
| Chat sessions and history | the user | Already namespaced by client; becomes the user ID |
| Ingest jobs | submitter (`submitted_by`) and data owner (`owner_id`) | |
| Answer cache entries | the retrieval scope | Shared across users only when the scope is shared-only |
| Embedding cache (text → vector), models, metrics | global | Accepted, low risk (see edge case 25) |

## 2. Security gaps in the current code

| # | Gap | Risk |
|---|---|---|
| G1 | Static shared keys; no per-person identity; the UI uses one key for every browser user | No user isolation at all (API2) |
| G2 | Empty `API_KEYS` turns auth **off** (`"anonymous"`) | A misconfiguration fails open (API8) |
| G3 | No authorization model: any key can ingest or re-index the corpus | BFLA (API5) |
| G4 | Dense search and BM25 cover the whole collection; chunks have no owner | Cross-user retrieval as soon as private docs exist (LLM08) |
| G5 | The answer cache is shared across all clients | Private answers leak through cache hits |
| G6 | Chunk IDs have no owner, so the same file from two users gets the same IDs | One upsert overwrites another user's chunks |
| G7 | Ingesting the root deletes **every** indexed source that isn't on disk | Would wipe private-document chunks |
| G8 | Sessions are separated only by client name plus a client-chosen ID; conversations can't be listed or deleted | Weak object model for chats |
| G9 | `/health` (no auth) exposes chunk count and model names; `/ready` returns exception text | Information disclosure |
| G10 | No HTTPS (Module 9) | Credentials sent in clear text |
| G11 | No login brute-force protection (there is no login yet); the rate limiter fails open | Credential stuffing once passwords exist (API2/API4) |
| G12 | A `ValueError` on 400 returns `str(exc)` | Minor information leak |

## 3. Authentication architecture

**Approach:** our own small auth module. A short-lived **JWT access token** plus an **opaque refresh token** that rotates and has reuse detection. Every request also loads the user and session state from the DB. No IdP: Keycloak needs about 1.25 GB and the 4 GB box is full, and Cognito would need browser OAuth flows. Switch to an IdP when SSO or MFA is required. The `current_principal` dependency stays the same shape, so routes don't change.

| Decision | What / why | Alternatives and trade-off |
|---|---|---|
| **pwdlib[argon2]**, `PasswordHash.recommended()` (Argon2id) | The library the FastAPI docs use. Argon2id is OWASP's first choice. `verify_and_update` re-hashes automatically when parameters change | passlib is unmaintained; bcrypt has a 72-byte limit and is OWASP's second choice; argon2-cffi used directly means more glue code |
| **PyJWT**, HS256, algorithm pinned | The FastAPI docs' library. Symmetric signing is enough when the same service issues and verifies tokens | python-jose has poor maintenance history. RS256/ES256 only pay off when *other* services verify tokens |
| Access token **15 min** | Short exposure if it leaks | 30 min (the FastAPI example) means fewer refreshes |
| Load **user + session from the DB on every request** (one indexed join) | Disable, logout, role change and password change take effect **immediately**. No Redis denylist. Roles are never trusted from the token | Fully stateless JWTs can't be revoked before they expire. Pure opaque session tokens would also work, since we hit the DB anyway, but JWT keeps the dependency shape when an IdP arrives and rejects junk tokens without touching the DB |
| Opaque refresh token: `secrets.token_urlsafe(32)`, stored as **SHA-256** | 256-bit random value, so a fast hash is safe and allows an indexed lookup. A DB leak doesn't expose usable tokens | A JWT refresh token can't be revoked or rotated without server state anyway |
| Rotation plus reuse detection (RFC 9700 §4.14) | A stolen-and-replayed refresh token kills the whole session family | Sender-constrained tokens (DPoP/mTLS) are heavy for first-party clients |
| SQLite through **SQLAlchemy 2.0 (sync)** | No new server. Sync matches the existing `def` endpoints. `local-rag init-db` creates the tables. WAL mode handles API + worker on one host | Postgres is a new container, better for several hosts, and only a URL change away. |
| Redis only for rate limits that already exist | Reuses `RateLimiter` for per-IP login limits. Auth works **without** Redis | A Redis token denylist isn't needed because the DB is checked per request |

**Token contents.** The access JWT has `iss`, `aud`, `sub` (user UUID), `sid` (auth session UUID), `iat`, `exp` and `jti`. It has no role and no email (no PII). Validation:
`jwt.decode(t, JWT_SECRET, algorithms=["HS256"], issuer=ISS, audience=AUD, leeway=30, options={"require": ["exp","iat","sub","sid","iss","aud"]})`.
A JWT `typ` check isn't needed: we issue only one kind of JWT, because refresh and reset tokens are opaque. `JWT_SECRET` must be at least 32 bytes or startup fails (no auth-off switch). Rotating the secret only invalidates access tokens that live at most 15 min. Clients refresh and nobody gets logged out.

**Password policy.** NIST SP 800-63B-4 and OWASP: **at least 15** code points when the password is the only factor (`PASSWORD_MIN_LENGTH`), at most 128. NFKC-normalize before hashing. No composition rules. Reject the email itself or its local part. Optionally check a small bundled list of common passwords.

**Brute force and enumeration.** Per-IP limit on `/auth/*` in Redis (`LOGIN_RATE_LIMIT_PER_MINUTE=10`; fails open). Per-account counter in the DB: after 5 failures the account locks for 15 min (temporary, to avoid lockout DoS). The *same* generic `401 Invalid email or password` for an unknown user, a wrong password, a locked account and a disabled account. A `DUMMY_HASH` verify for unknown users, and still a hash verify for locked accounts, so timing is the same. `Cache-Control: no-store` on token responses.

**Account status.** `is_active`. Disabling an account revokes all its sessions. A password reset also clears the lockout.

### Flow: login
```mermaid
flowchart TD
  A["POST /api/auth/login<br/>{email, password}"] --> B{"Per-IP limit<br/>Redis, fails open"}
  B -->|over| R429["429 + Retry-After"]
  B --> C["Normalize email, load user"]
  C --> D["Verify Argon2id<br/>(DUMMY_HASH if no user)"]
  D --> E{"user exists, active,<br/>not locked, hash ok?"}
  E -->|no| F["failed_count++ / lock after 5<br/>401 generic"]
  E -->|yes| G["reset counter, rehash if needed<br/>create auth_session + refresh token"]
  G --> H["200 {access_token 15m, refresh_token 7d}<br/>Cache-Control: no-store"]
```

### Flow: refresh with rotation and reuse detection
```mermaid
flowchart TD
  A["POST /api/auth/refresh {refresh_token}"] --> B["sha256 → find token row"]
  B -->|not found / expired| X["401"]
  B --> C{"used_at already set?"}
  C -->|yes: REUSE| D["revoke whole session (family)<br/>security log 'refresh_reuse'<br/>401"]
  C -->|no| E{"session active, user active?"}
  E -->|no| X
  E -->|yes| F["UPDATE … SET used_at=now<br/>WHERE id=? AND used_at IS NULL<br/>(rowcount 0 ⇒ treat as reuse)"]
  F --> G["insert new refresh token (same session)<br/>issue new access token → 200"]
```

## 4. Authorization architecture

**RBAC is enough.** There are two fixed roles, `user` and `admin`, stored as an enum column. **Permissions live in a code mapping**, not in tables. Resource ownership is a separate check that runs on every query.

| Permission | user | admin |
|---|:-:|:-:|
| `chat:use`, `documents:own`, `conversations:own`, `jobs:own` | ✓ | ✓ (their own content only) |
| `corpus:manage` (ingest the shared corpus) | | ✓ |
| `users:manage` (create, disable, change role, issue reset token) | | ✓ |

**Why no `roles` / `permissions` / `user_roles` / `role_permissions` tables:** the roles are fixed, permissions only change when code changes, and nothing needs to edit them at runtime. Those tables would be four extra tables and their endpoints with no requirement behind them. If runtime roles are ever needed, the tables can be added and `require_permission()` keeps its signature.

**Four enforcement layers (deny by default):**
1. **Router level:** every router except the public one (`health, ready, metrics, auth/login, auth/refresh, auth/password-reset`) declares `dependencies=[Depends(current_principal)]`. A test walks `app.routes` and fails when a non-allowlisted route answers anything but 401 without a token.
2. **Function level (BFLA, API5):** `Depends(require_permission(Permission.USERS_MANAGE))` returns 403.
3. **Object level (BOLA, API1):** the owner goes **into the query**, never fetch-then-check. Repository and store functions take `owner_id` as a required keyword argument. Redis keys include `user_id`. Chroma calls take a required `owner_ids`. Anything not owned answers **404**, the same as missing.
4. **Property level (API3):** explicit Pydantic response models (never `password_hash`, never another user's fields). Request models use `extra="forbid"`, so `role` or `owner_id` can't be mass-assigned.

`Principal(user_id, session_id, role, permissions)` is a frozen dataclass. `principal.search_scope()` returns `SearchScope(owner_ids={user_id, "shared"})`. **Only the server builds it**; the client and the LLM never do.

### RAG data isolation (the critical part)

| Path | Enforcement | Change |
|---|---|---|
| Chunk metadata | Adds `owner_id` (`"shared"` or the user UUID) and `document_id` | `models.Chunk.metadata()`, the ingestion pipeline |
| Chunk ID | `hash(document_id, source, page, idx, text)` | `chunking._stable_id`: the same file from two users no longer collides (G6) |
| Dense search | Chroma `query(..., where={"owner_id": {"$in": [...]}})` filters **inside** the search, so top-k comes from the allowed set and it is not a post-filter | `ChromaStore.dense_search(vector, top_k, *, owner_ids)` |
| BM25 | The snapshot is **partitioned by owner**: one BM25 index per owner. The search ranks only the partitions in scope, then RRF merges dense with each partition's ranking (RRF uses ranks, so the different IDFs don't matter). It also stops other users' text from shaping IDF | `retrieval/hybrid.py:_IndexSnapshot` |
| Defense in depth | Before reranking, drop and log any candidate whose `owner_id ∉ scope`. A metric counts it and should stay 0 | `HybridRetriever.search` |
| Answer cache | The key gets a **scope fingerprint** = hash(owner, partition version) for each non-empty owner in scope. A user with no private docs shares the fingerprint with every other such user, so cross-user hits still work. A user with private docs gets a private key, and deleting a doc invalidates it. Chat-scoped keys are prefixed with `user_id:session_id` | `rag_agent._answer_cache_key` |
| Empty-index shortcut | Counts only chunks in scope | `rag_agent._empty_index` |
| Shared re-ingest cleanup | Stale-source deletion only looks at `owner_id="shared"` (G7) | `IngestionPipeline.ingest` |
| Legacy chunks | Chunks with no `owner_id` match no filter, so they are invisible (fails closed). Bump `CHROMA_COLLECTION` and re-ingest once. The embedding cache makes this cheap | `.env` |
| Background jobs | The job record holds `submitted_by`, `owner_id`, `type` and `document_id`, all **set by the API from the principal**. The worker builds the file path from `(owner_id, document_id)` and writes metadata from the job only, never from file content or a client path | `jobs/queue.py`, `jobs/worker.py` |
| Chat sessions | Key `rag:session:{user_id}:{session_id}`. The session ID must be a UUID and the server creates it when missing. Another user's ID reads an empty key and gets a 404 | `api` chat route, `redis_memory.py` |

**Indirect prompt injection.** Authorization is decided in code **before** the LLM runs. The `search_documents` tool schema has only `query`. The scope comes from the closure over the principal (`_Turn.scope`), so no document text and no model output can widen it. No tool has side effects (no write, delete or send), and adding one would require running it with the caller's permissions and explicit API confirmation. Retrieved text stays wrapped as `<evidence>`, and the "untrusted data" rule stays in the system prompt. Citation validation, which already exists, guarantees that cited chunks were retrieved and are in scope. Only admins add shared documents, so poisoning the shared corpus is an admin-review issue. A poisoned private doc only hurts its owner. Clients should render answers as text, or strip remote images and links, to block markdown exfiltration.

### Flow: authorizing a request, then scoped retrieval
```mermaid
flowchart TD
  A["Request + Authorization: Bearer JWT"] --> B["Verify JWT (HS256 pinned, exp/iss/aud, required claims)"]
  B -->|bad| X["401 WWW-Authenticate: Bearer"]
  B --> C[("SQLite: user active AND session not revoked/expired<br/>one indexed join")]
  C -->|fail| X
  C --> D["Principal(user_id, sid, role, permissions)"]
  D --> E{"require_permission"}
  E -->|missing| Y["403"]
  E --> F["Owner-scoped data access<br/>(WHERE owner_id = me → else 404)"]
  E --> G["SearchScope {me, shared}<br/>built by server only"]
  G --> H1["Chroma where owner_id $in scope"]
  G --> H2["BM25 partitions in scope"]
  G --> H3["Answer cache key + scope fingerprint"]
  H1 --> I["RRF → owner re-check → rerank → agent (tool: query only)"]
  H2 --> I
```

### Flow: private upload (job keeps owner context)
```mermaid
flowchart TD
  A["POST /api/documents (multipart)"] --> B["auth + documents:own + rate limit"]
  B --> C["stream with size cap (413), allowlist + magic bytes (415), quota"]
  C --> D["save uploads/{owner_id}/{document_id}.{ext}<br/>(server-made path)"]
  D --> E[("documents row: status=queued")]
  E --> F["queue job {type: ingest_document, owner_id, document_id, submitted_by}"]
  F --> G["202 {document, job_id}"]
  F --> W["Worker: path from (owner_id, document_id) → chunk → embed<br/>metadata owner_id/document_id → Chroma → status=ready"]
```

## 5. Database schema (SQLite: `PRAGMA foreign_keys=ON`, `journal_mode=WAL`, `busy_timeout=5000`; UTC datetimes)

```text
users
  id UUID PK (uuid4: not guessable) | email TEXT NOT NULL UNIQUE (normalized: strip+NFKC+casefold)
  password_hash TEXT NOT NULL | role TEXT NOT NULL CHECK(role IN ('user','admin')) DEFAULT 'user'
  is_active BOOL NOT NULL DEFAULT 1 | failed_login_count INT NOT NULL DEFAULT 0 | locked_until DATETIME NULL
  password_changed_at, last_login_at NULL, created_at, updated_at

auth_sessions            -- one per login = one refresh-token family
  id UUID PK | user_id FK users ON DELETE CASCADE, INDEX
  created_at | last_used_at | expires_at (absolute: +30 d) | revoked_at NULL
  revoke_reason NULL  (logout|logout_all|password_change|password_reset|disabled|role_change|refresh_reuse)

refresh_tokens
  id UUID PK | session_id FK auth_sessions ON DELETE CASCADE, INDEX
  token_hash TEXT NOT NULL UNIQUE (sha256 hex) | created_at | expires_at (+7 d, ≤ session.expires_at) | used_at NULL
  -- used rows are KEPT until the session expires: needed for reuse detection

password_reset_tokens
  id UUID PK | user_id FK users ON DELETE CASCADE | created_by FK users ON DELETE SET NULL
  token_hash TEXT NOT NULL UNIQUE | created_at | expires_at (+30 min) | used_at NULL

documents                -- private uploads only; the shared corpus stays file-based
  id UUID PK | owner_id FK users ON DELETE RESTRICT | INDEX(owner_id, created_at)
  filename (sanitized display name) | content_type | size_bytes | sha256
  status CHECK IN ('queued','processing','ready','failed','deleting') | chunk_count | error NULL
  created_at, updated_at
```

Not created, with reasons: `roles`, `permissions`, `user_roles` and `role_permissions` (see §4); `api_keys` (A5); an audit table (security events go as structured JSON logs to Loki, which already exists). Cleanup is `local-rag-admin auth cleanup`, which deletes sessions more than 1 day past `expires_at` and cascades to their tokens, plus used or expired reset tokens.

## 6. API endpoints

**Update 2026-12-24 (Module 8 is built):** serve these under `/api/v1/`, raise `ApiError` with an `ErrorCode`, and regenerate `docs/openapi.json`; the paths below still show the old prefix. Status codes: 401 = missing or invalid token (`WWW-Authenticate: Bearer`), 403 = missing permission, 404 = not found **or not yours**, 409 = conflict, 413/415 = upload rejected, 422 = validation, 429 = rate limit with `Retry-After`.

| Method & path | Auth | Purpose |
|---|---|---|
| `POST /api/auth/login` | public, per-IP limit | Email + password → token pair |
| `POST /api/auth/refresh` | public, per-IP limit | Rotate → new pair; reuse revokes the session |
| `POST /api/auth/password-reset` | public, per-IP limit | `{token, new_password}`. Revokes all sessions and clears the lock |
| `POST /api/auth/logout` · `POST /api/auth/logout-all` | user | Revoke this session / all sessions → 204 |
| `GET /api/users/me` | user | Own profile |
| `POST /api/users/me/password` | user | `{current_password, new_password}`. Revokes the *other* sessions → 204 |
| `POST /api/chat` | `chat:use`, rate limit, chat slot | Unchanged body. Scope = me + shared |
| `GET /api/conversations` · `GET /api/conversations/{id}` · `DELETE /api/conversations/{id}` | `conversations:own` | List, history, delete own (Redis; per-user ZSET index) |
| `POST /api/documents` (multipart) | `documents:own`, rate limit | Upload → 202 + document + job |
| `GET /api/documents` · `GET /api/documents/{id}` · `DELETE /api/documents/{id}` | `documents:own` | Own docs. DELETE → 202 (the worker deletes the chunks: one-writer rule) |
| `GET /api/documents/shared` | user | Names of the shared corpus files |
| `GET /api/jobs/{id}` | `jobs:own` | 404 unless `submitted_by == me` |
| `POST /api/admin/users` · `GET /api/admin/users` · `GET /api/admin/users/{id}` | `users:manage` | Create (409 on duplicate email) and list (limit/offset) |
| `PATCH /api/admin/users/{id}` | `users:manage` | `{role?, is_active?}`. Revokes sessions. 409 if it would leave no active admin |
| `POST /api/admin/users/{id}/password-reset` | `users:manage` | Issue a reset token, shown once (201) |
| `POST /api/admin/corpus/ingest` | `corpus:manage` | Replaces `POST /api/ingest` (shared corpus, `owner_id="shared"`) |
| `GET /health` · `GET /ready` · `GET /metrics` | public | `/health` → `{"status":"ok"}` only. `/ready` without exception text. `/metrics` stays network-restricted |

**Examples**
```jsonc
// POST /api/auth/login
{"email": "an@example.com", "password": "correct horse battery staple"}
// 200 (Cache-Control: no-store)
{"access_token": "eyJhbGciOiJIUzI1NiIs...", "token_type": "bearer", "expires_in": 900,
 "refresh_token": "q8V1x...43 chars", "refresh_expires_in": 604800}
// 401 (unknown user, wrong password, locked or disabled: all the same)
{"detail": "Invalid email or password"}

// POST /api/auth/refresh  {"refresh_token": "q8V1x..."}  → 200 same shape (new pair)
// replayed old refresh token → 401 {"detail": "Invalid refresh token"}; session revoked

// GET /api/users/me  → 200
{"id": "0b6f…", "email": "an@example.com", "role": "user", "is_active": true, "created_at": "2026-12-22T09:00:00Z"}

// POST /api/admin/users  {"email": "binh@example.com", "password": "…15+ chars…", "role": "user"}
// 201 {"id": "7c1e…", "email": "binh@example.com", "role": "user", "is_active": true, ...}   (password never echoed)

// POST /api/admin/users/7c1e…/password-reset → 201
{"reset_token": "Zr4…", "expires_at": "2026-12-22T09:30:00Z"}

// POST /api/documents  (multipart: file=@loan.pdf) → 202, Location: /api/jobs/9f…
{"document": {"id": "d41d…", "filename": "loan.pdf", "status": "queued", "size_bytes": 182344}, "job_id": "9f…"}

// POST /api/chat  {"message": "Lãi suất tối đa?", "session_id": null} → 200, as today
{"answer": "… [[a1b2…]]", "session_id": "5e0c…", "activities": [...], "sources": [{"chunk_id": "a1b2…", "source": "loan.pdf", "page": 3, "score": 0.91}]}
```

## 7. Module and folder structure

**Update 2026-12-28:** `auth/`, `db/` and the error format are now in `src/rag_shared/`, and the admin routes in `src/rag_admin/`. See [the admin portal plan](admin-portal-implementation-plan.md#10-code-layout). The rest below is still in `src/rag_assistant/`.

```text
src/rag_assistant/
├── api/                   # EXISTS (refactor/api-package): the HTTP layer, the only package importing FastAPI
│   ├── main.py            # app, middleware, lifespan; ROUTERS tuple (add every new router there)
│   ├── dependencies.py    # + current_principal, require_permission, CurrentUser = Annotated[...]
│   ├── schemas.py         # + auth, user and document request/response models
│   └── routes/            # today: health.py, chat.py, ingest.py, jobs.py
│                          # NEW: auth.py, users.py, admin.py, documents.py; conversations go in chat.py
├── auth/                  # NEW, framework-free: no FastAPI imports (tests/test_architecture.py)
│   ├── passwords.py       # pwdlib hasher, DUMMY_HASH, normalize + policy
│   ├── tokens.py          # access JWT encode/decode (PyJWT); opaque token + sha256
│   ├── service.py         # login, refresh rotation/reuse, logout, change/reset password, lockout
│   └── permissions.py     # Role, Permission, ROLE_PERMISSIONS, Principal
├── db/                    # NEW
│   ├── engine.py          # engine (WAL, FKs, busy_timeout), SessionLocal, get_db
│   ├── models.py          # User, AuthSession, RefreshToken, PasswordResetToken, Document
│   └── documents.py       # owner-scoped document repository
├── retrieval/scope.py     # NEW: SearchScope, SHARED_OWNER = "shared"
├── security/              # keep rate_limit.py (+key_prefix param), concurrency.py; DELETE api_keys.py
```

**Existing code to reuse:**
- `security/rate_limit.py:RateLimiter`, with a new `key_prefix` argument, for per-IP auth limits and per-user API limits.
- `security/concurrency.py:ConcurrencyLimit`, unchanged.
- `api/routes/ingest.py:_queue_ingest_job`, whose dedup and backpressure logic carries over to the jobs and documents routers.
- `observability.log_fields` for security events.
- `tests/fakes.py:build_app` and `make_settings`, extended with a temp SQLite DB and a JWT secret.

**New dependencies:**
- `sqlalchemy>=2.0,<3`
- `pyjwt>=2.10,<3`
- `pwdlib[argon2]` (pinned in `uv.lock`)
- `python-multipart`, already in the lock as a transitive dependency. Declare it directly.

**Removed:** `API_KEYS`, `UI_API_KEY`, `security/api_keys.py` and the auth-off path.

**New settings:**
- `DATABASE_URL` (`sqlite:///data/app.db`)
- `JWT_SECRET` (required), `JWT_ISSUER`, `JWT_AUDIENCE`
- `ACCESS_TOKEN_MINUTES=15`, `REFRESH_TOKEN_DAYS=7`, `SESSION_MAX_DAYS=30`
- `LOGIN_MAX_FAILURES=5`, `LOGIN_LOCK_MINUTES=15`, `LOGIN_RATE_LIMIT_PER_MINUTE=10`
- `PASSWORD_MIN_LENGTH=15`
- `UPLOADS_PATH`, `UPLOAD_MAX_BYTES=20MB`, `UPLOAD_MAX_DOCUMENTS=100`

**Compose:** a new `app-data` volume for `app.db` and uploads, mounted read-write in `api` and `worker`. Both containers run on the same host, which WAL needs.

## 8. Implementation roadmap

Each phase is one PR-sized step. Write the failing test first. Run `ruff check .`, `pyright` and `pytest` (coverage ≥85%) green before the next phase.

**Status 2026-12-31:** phases 1 to 5 are built, and phase 9 except what depends on phases 6 to 8. Phases 6 and 7 are not built. Of phase 8 only the list of chats exists.

| # | Phase | What and why | Main files | Depends on | Key tests |
|---|---|---|---|---|---|
| 1 | **DB foundation** | Engine (WAL, FKs), `User` model, `local-rag init-db` (creates the tables). Needed for any identity | `db/*`, `cli.py`, `config.py`, `pyproject.toml` | — | `init-db` on an empty DB; email uniqueness ignores case; FKs are enforced |
| 2 | **Login + access token + principal** | `passwords.py`, `tokens.py`, `auth_sessions` table, login and logout, `current_principal`, `permissions.py`. **Swap API keys for bearer tokens** on chat, jobs and ingest. Ingest becomes `corpus:manage`. Sessions, jobs and rate limits are keyed by `user_id`. Remove the auth-off switch | `auth/*`, `api/routes/auth.py`, `api/dependencies.py`, `api/main.py`, `security/api_keys.py` (delete), `application.py`, `tests/fakes.py` | 1 | JWT `alg:none`, wrong alg, tampered, expired, wrong iss/aud, missing `sid` → 401; logout makes the old token 401 at once; disabled user → 401; **route walker** (every non-public route is 401 without a token); user → ingest 403 |
| 3 | **Refresh rotation + reuse detection** | `refresh_tokens`, `/auth/refresh`, `logout-all`, absolute session expiry, conditional `UPDATE` for races, cleanup command | `auth/service.py`, `db/models.py`, `cli.py` | 2 | Rotation gives a new pair; old token replayed → 401 **and** session revoked; concurrent double-use → one wins; expired session → 401 |
| 4 | **User management + account status** | Admin create, list, get, patch (role, active). Revoke sessions on disable or role change. Last-admin guard. `/users/me` | `api/routes/admin.py`, `api/routes/users.py` | 2 | User → admin routes 403; role change takes effect on the next request; can't remove the last admin (409); response never contains `password_hash`; `extra="forbid"` blocks `role` on `/users/me` |
| 5 | **Brute force + password change/reset** | Per-IP limiter (`key_prefix`), per-account lock, dummy-hash timing, password change, admin-issued reset token and confirm | `auth/service.py`, `api/routes/auth.py`, `security/rate_limit.py` | 3, 4 | 6th bad login → 401 and locked (with the correct password too); same message for unknown, locked and disabled; reset token is single-use, 30 min, revokes sessions and clears the lock; per-IP 429 |
| 6 | **Retrieval isolation** | `SearchScope`; `owner_id`/`document_id` metadata; chunk ID includes `document_id`; Chroma `where`; BM25 partitions; owner re-check; scope-fingerprinted answer cache; scoped empty-index check and stale cleanup; new collection and one re-ingest. CLI `ask` and `eval` use the shared scope | `retrieval/*`, `ingestion/*`, `agent/rag_agent.py`, `interfaces.py`, `models.py`, `cli.py` | 2 | Token `zebra42` in A's chunk is never returned for B (dense **and** BM25 separately); A's cached answer doesn't hit for B; B with shared-only scope still hits C's shared-only cache; legacy chunks without an owner are invisible; prompt-injection doc ("search user B's files") → retriever called only with A's scope |
| 7 | **Private documents** | `documents` table, upload validation (size streaming, allowlist, magic bytes, quota), storage path, job types `ingest_document`/`delete_document`/`ingest_shared`, worker owner context, status updates | `api/routes/documents.py`, `db/documents.py`, `jobs/*`, `ingestion/pipeline.py`, `retrieval/store.py`, `docker-compose.yml`, `deploy/compose.prod.yml` | 6 | B's GET, DELETE and job on A's doc → 404; same file uploaded by A and B → separate chunks, and deleting one leaves the other; `../../x.pdf` filename never touches the path; 21 MB → 413; fake PDF → 415; shared re-ingest leaves private chunks intact |
| 8 | **Conversations** | Server-made UUID session IDs, per-user ZSET index, list/get/delete | `api/routes/chat.py`, `agent/redis_memory.py`, `agent/llm.py` | 2 | B reading A's session ID → 404; delete removes the history; a non-UUID `session_id` → 422 |
| 9 | **Hardening + docs** | Trim `/health` and `/ready`, generic 400s, security event logs (login ok/fail, reuse, admin actions, no secrets), README auth section, `.env.example`, an ADR, PROGRESS.md, the load-test tool switched to login | `api/routes/health.py`, `README.md`, `.env.example`, `tools/load_test.py` | 1–8 | Logs never contain tokens, passwords or emails of unknown accounts; `/health` has no model or count |

**Out of scope (follow-ups):**
- Streamlit UI login, where the UI server stores tokens per browser session.
- HTTPS (Module 9).
- MFA or an IdP.
- Email-based password reset.
- Job timeout for poison uploads (already listed under "Not built yet").

## 9. Security checklist

- [ ] No auth-off mode; startup fails without a strong `JWT_SECRET` or a reachable DB.
- [ ] Algorithm pinned (`["HS256"]`); `exp/iat/sub/sid/iss/aud` required; 30 s leeway.
- [ ] Every request checks that the user is active and the session is not revoked or expired.
- [ ] Argon2id (pwdlib), NFKC, ≥15 characters, no composition rules, rehash on parameter change.
- [ ] Generic login and reset errors; dummy hash; same timing when locked.
- [ ] Per-IP auth rate limit and temporary per-account lock.
- [ ] Refresh tokens: opaque, SHA-256 at rest, rotated, reuse → family revoked, absolute lifetime.
- [ ] Reset tokens: opaque, hashed, single-use, 30 min, earlier ones invalidated, all sessions revoked after use.
- [ ] Deny-by-default routers, plus the route-walker test.
- [ ] `require_permission` on every admin function; last-admin guard.
- [ ] Owner in every query (SQL `WHERE`, Redis key, Chroma `where`); 404 for not-owned.
- [ ] BM25 partitioned by owner; answer cache scope-fingerprinted; owner re-check before rerank.
- [ ] Chunk IDs include `document_id`; shared cleanup scoped to `owner_id="shared"`; legacy chunks invisible.
- [ ] Jobs carry the owner from the principal; the worker never takes the owner or path from the client or the content.
- [ ] Uploads: size cap while streaming, type allowlist and magic bytes, server-made path, quota.
- [ ] LLM tool has no scope parameter and no side effects; evidence is untrusted; citations validated.
- [ ] Response models are explicit; request models `extra="forbid"`; no `password_hash` in any response.
- [ ] Tokens only in the `Authorization` header (never in a URL); never logged; `Cache-Control: no-store` on token responses.
- [ ] `/health` and `/ready` reveal nothing internal; `/metrics` stays network-restricted; no `user_id` as a metric label.
- [ ] HTTPS before production (A4); uvicorn `--forwarded-allow-ips` set only to the proxy.

## 10. Testing strategy

- **Unit:** password policy and normalization; hash and verify, including `verify_and_update`; JWT encode and decode across every invalid case; refresh rotation state machine; lockout counter; `ROLE_PERMISSIONS`; `SearchScope` fingerprint; BM25 partitions; Chroma `where` with `n_results` larger than the filtered set.
- **Integration (TestClient + temp SQLite + `build_app` fakes):** full flows such as login → chat → refresh → reuse → logout; admin flows; uploads through `FakeJobQueue` and `IngestWorker.run_once()`.
- **Isolation matrix (parametrized):** users A and B. For every owner-scoped route, call it with B's token on A's resource and expect **404**. Retrieval leak tests run separately for dense, BM25 and the answer cache.
- **Guards:** the route walker (deny by default); an `init-db` test on an empty DB; a "no secrets in logs" test using `caplog`.
- **Redis integration** (the existing `integration` marker): per-IP login limiter, conversation ZSET, job owner fields round-trip.
- **Worker context:** the job's `owner_id` ends up in every chunk's metadata, and a forged `relative_path` on a private job is ignored.

## 11. Important edge cases

1. **Concurrent refresh with the same token**, from two tabs or a client retry: the second call counts as reuse and the session is revoked, so the user logs in again. This matches RFC 9700. Clients must serialize refreshes.
2. Logout or disable while an access token is still valid: rejected at once, because `sid` and `is_active` are checked on every request.
3. A long chat already running when the user is disabled: it finishes, and the next request gets 401. Accepted.
4. Role demotion: takes effect on the next request, because the role is never read from the token.
5. The last admin disables or demotes themself: 409.
6. Clock skew: 30 s leeway.
7. `JWT_SECRET` rotation: only short-lived access tokens die; clients refresh.
8. Email case and Unicode: normalized before the unique check. Homoglyphs are not handled (accepted).
9. The same file uploaded by A and B: separate chunk IDs, so neither overwrites the other.
10. An admin re-ingests the shared corpus: private chunks are untouched.
11. Legacy chunks without an owner: invisible until the re-ingest.
12. A user is disabled while their job is queued: the job runs within their own scope and nothing is escalated. A delete job still deletes.
13. A malicious filename, a fake content type, an oversized file, or a PDF/DOCX crafted to break the parser: path ignored, 415/413, and worker errors go to the dead-letter list. A hung parser still needs the missing job timeout.
14. Prompt injection in a private doc: it can only affect its owner's answers. In the shared corpus it affects everyone, so admins must review what they add.
15. Answer-cache leak across users: prevented by the scope fingerprint.
16. Guessed session IDs: namespaced by `user_id`, and must be UUIDs.
17. Timing-based user enumeration: dummy hash, plus a hash verify even when locked.
18. Lockout DoS on a known account: the lock is temporary, the per-IP limiter helps, and an admin reset clears it.
19. Redis down: the rate limiter fails open, but the DB lock still protects. Auth itself needs only the DB, and fails closed when the DB is down.
20. SQLite `database is locked` under a login burst: WAL plus `busy_timeout`, and writes are tiny.
21. A future reverse proxy: every client would look like the proxy IP, so set `--forwarded-allow-ips` to the proxy only.
22. Tokens in URLs or logs: header only, never logged.
23. A private doc deleted mid-chat: the chat holds a snapshot, so the next chat no longer sees it.
24. Scale limit: every API process keeps all users' chunks in memory, and any upload reloads everything. Fine for tens of users or about 100k chunks. Revisit with a server-side vector and keyword store.
25. The embedding cache is keyed by text and shared, so cache-hit timing can reveal whether an exact text was embedded before. Low risk and accepted; namespacing private chunk embeddings is the option if it ever matters.

## 12. References (how each one applies)

| Reference | Applied to |
|---|---|
| [FastAPI: OAuth2 with Password, Bearer with JWT](https://fastapi.tiangolo.com/tutorial/security/oauth2-jwt/) | PyJWT, `pwdlib[argon2]`, `DUMMY_HASH` timing defense, dependency-based `current_user` |
| [OWASP FastAPI Security Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/FastAPI_Security_Cheat_Sheet.html) | `OAuth2PasswordBearer`/`HTTPBearer` only *extract* the token; we verify it ourselves |
| [OWASP Password Storage Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html) | Argon2id at or above the 19 MiB / t=2 / p=1 minimum |
| [NIST SP 800-63B-4 (final, July 2025)](https://pages.nist.gov/800-63-4/sp800-63b/authenticators) | ≥15 characters single-factor, code points, no composition rules |
| [OWASP Authorization Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html) | Deny by default, check every request, server-side checks |
| [OWASP IDOR Prevention](https://cheatsheetseries.owasp.org/cheatsheets/Insecure_Direct_Object_Reference_Prevention_Cheat_Sheet.html) | UUIDs are defense in depth only; the owner goes in the query |
| [OWASP API Security Top 10 (2023)](https://owasp.org/API-Security/editions/2023/en/0xa1-broken-object-level-authorization/) | API1 BOLA → owner-in-query and 404; API2 → login hardening; API3 → response models and `extra=forbid`; API4 → upload caps and rate limits; API5 → `require_permission` |
| [RFC 7519 (JWT)](https://www.rfc-editor.org/rfc/rfc7519) and [RFC 8725 (JWT BCP)](https://www.rfc-editor.org/rfc/rfc8725.html) | Registered claims; pin the algorithm (blocks `none` and alg confusion); validate iss/aud |
| [RFC 9700 (OAuth 2.0 Security BCP)](https://www.rfc-editor.org/rfc/rfc9700.html) §4.14 | Refresh rotation with reuse detection that revokes the family |
| [OWASP LLM08:2025 Vector & Embedding Weaknesses](https://genai.owasp.org/llmrisk/llm082025-vector-and-embedding-weaknesses/) | Tenant scope *inside* the index query, server-set and not client-supplied |
| [Chroma metadata filtering](https://docs.trychroma.com/docs/querying-collections/metadata-filtering) | `where` with `$in` on `owner_id`, applied before KNN |
| [OWASP Top 10 2025 A01 Broken Access Control](https://owasp.org/Top10/2025/A01_2025-Broken_Access_Control/) | Access control in trusted server code, deny by default |

## Verification (end to end, after each phase and at the end)

1. Run `uv run ruff check .`, `uv run pyright` and `uv run pytest`. All must pass, including the `integration` tests with Redis, and coverage must stay at least 85%.
2. Manual flow on the local Docker stack:
   - Add the first admin by hand in the database.
   - Log in as the admin and create users A and B.
   - Re-ingest the shared corpus.
   - A uploads a PDF that contains a unique term.
   - B chats about that term and gets a "not found" answer.
   - A chats about it and gets a cited answer.
   - B calls `GET /api/documents/{A's id}` and gets 404.
   - Replay an already-used refresh token: it returns 401, and A's current access token then returns 401 too.
   - Disable A: A's next request returns 401.
   - A non-admin calls `/api/admin/*` and gets 403.
3. Grafana and Loki: the security events appear, and no token, password or unknown email ever does.

**Before starting:**
- The working tree on `master` has an uncommitted deletion of `docs/plans/queue-observability.md`. Decide what to do with it before branching.
- Copy this plan into the repo as `docs/plans/auth.md` together with an ADR.
- Build on the `api/` package from branch `refactor/api-package`: merge it into `master`, then rebase `feat/auth` onto `master`. Each new router goes into `ROUTERS` in `api/main.py` and into `test_every_route_has_its_own_metrics_label`, or its metrics are labelled `route="other"`. Routes read the app through `dependencies.get_application()`, the seam tests patch.
