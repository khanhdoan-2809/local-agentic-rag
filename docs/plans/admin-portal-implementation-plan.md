# Admin Portal: implementation plan

Status: draft, 2026-12-26. Nothing here is built.

This plan builds on [auth.md](auth.md). auth.md stays the design for identity: users, passwords, tokens, permissions and data isolation. This file covers what the portal adds, and the order to build both. **Where the two disagree, [section 3](#3-changes-to-authmd) wins.**

## 1. Goal and scope

A separate web app where an admin can:

- see, create, edit, disable and re-enable user accounts
- change a user's role
- end a user's sessions and issue a password reset token
- see who changed what (audit log)
- see how much each user uses the platform (after the first release)

**First release (MVP):** milestones M1 to M7 below. Usage analytics is M8.

**Not in scope**

| Left out | Why | Add it when |
|---|---|---|
| Role and permission editor (custom roles) | Permissions change only when code changes (auth.md §4) | Someone needs to change them without a release |
| `SUPER_ADMIN` and `SUPPORT` roles | One small organization, no support team | A second kind of staff user exists |
| Invitations, email verification | There is no email service (auth.md, password reset decision) | Email is set up |
| Phone number, username | Nothing uses them, and a phone number is extra personal data | A feature needs them |
| Permanent user deletion | It must also remove private documents, chunks and chats. Disabling covers the need | A retention or erasure rule requires it |
| Reading users' chats or private documents | Decided in auth.md: admins have no content access | Never by default |
| Suspicious-login detection, MFA | Needs an identity provider or much more data | See auth.md §8, out of scope |

## 2. Where the project is today

| Needed for a portal | Today |
|---|---|
| User accounts, login | None. Static keys in `API_KEYS`; every key can do everything |
| SQL database, ORM, migrations | None |
| Browser frontend | None. The Streamlit UI shares one API key for all its users |
| API conventions | **Done**: `/api/v1`, RFC 9457 errors with a stable `code`, a tested `docs/openapi.json` ([ADR 0001](../adr/0001-api-contract.md)) |
| Request IDs, JSON logs, metrics | **Done** |
| Conversation list | **Partly done**: `GET /api/v1/conversations` with a per-client index in Redis. Get, delete and UUID-only session IDs from auth.md phase 8 are still missing |
| Token usage | Not recorded. Ollama's response includes it, but no code reads it; `from_converse()` drops Bedrock's |
| HTTPS | None. Ports 8000 and 8501 are open to one IP address |

## 3. Changes to auth.md

### Decisions

| # | Topic | auth.md says | Now | Why |
|---|---|---|---|---|
| C1 | Database | SQLite file on the backend server (A7) | **PostgreSQL on its own host**: Amazon RDS in production, a container for development and CI ([section 4](#database-host)) | User accounts survive the loss of the backend server, the database takes none of its 4 GB of RAM, and a second backend server can be added later. SQLite is a local file, so it cannot run on another host |
| C2 | Roles | `user`, `admin`, mapped to permissions in code | **Unchanged**, plus two permissions: `audit:read` and `usage:read`, both for admins | No role tables or role editor needed |
| C3 | Audit | JSON logs in Loki, no table | **An `audit_logs` table** for admin actions. Login events stay in Loki | The portal must query it, and it can commit together with the change |
| C4 | Browser tokens | Tokens in the JSON body; a browser app "would need a BFF, or HttpOnly cookies plus CSRF protection" (A3) | **Separate browser endpoints**: the refresh token goes in an HttpOnly cookie, the access token in memory ([section 5](#5-browser-login)) | Page scripts can never read the long-lived token. Every other endpoint keeps using a bearer token |
| C5 | New accounts | The admin types a password for the user | **No password in the request.** The API returns a single-use setup token, valid 24 h, and the user sets their own password | No admin ever knows a user's password. Reuses the reset-token table and endpoint |
| C6 | Shared ingest | `POST /api/ingest` replaced by `/api/admin/corpus/ingest` | **Keep `POST /api/v1/ingest`** and require `corpus:manage` | Removing a v1 path breaks the contract (ADR 0001) |
| C7 | Streamlit login | Out of scope (A5) | **In scope, minimal**: a login form in the UI, in the same milestone that removes API keys | Without it, M2 breaks the only UI |
| C8 | New routes | Each new router goes in `ROUTERS` | **v1 only.** `API_ROUTERS` in `api/main.py` also mounts everything on the deprecated `/api/...` paths, so new routers need their own tuple, which `_known_routes()` must read too | Never publish a new endpoint on a deprecated path. Unknown routes are labelled `other` in the metrics |
| C9 | Admin password reset | Issuing a token changes nothing until the token is used | **Issuing it ends all sessions and disables the old password at once** | It works for a compromised account, and the user notices if an admin does it without being asked |
| C10 | Servers | One API serves users and admins | **Two servers**: chat for users, and a small one with the portal and its own admin API ([section 4](#4-architecture)) | A busy, broken or hacked chat server doesn't take the admin side with it, and the admin side can be closed to the internet |

### Consequences for the API contract

Moving `/api/v1` from API keys to bearer tokens is a breaking change, which ADR 0001 says needs a new prefix. All clients are ours (auth.md A2), so this plan makes a **one-time exception** and records it in a new ADR in M2. `ErrorCode.INVALID_API_KEY` stays in the enum, unused, because codes are never removed within v1.

### Please confirm

- **Amazon RDS (C1)** as the database host. It is the natural fit because everything else is on AWS. It adds a monthly cost: check the current Singapore price before M7.
- **Setup tokens (C5).** The cost is one extra step: the admin passes the token to the user outside the app.
- **The contract exception** above.
- **The second server (C10).** It adds a monthly cost (server, disk, public IPv4 address): check the price before M7.

**A limit to accept:** an admin who issues a reset token could use it to log in as that user. "No content access" therefore means *no quiet access*: the reset is in the audit log, all the user's sessions end, and their old password stops working. Preventing it fully needs email or an identity provider.

## 4. Architecture

```mermaid
flowchart TD
    U["Users"] -->|HTTPS| UP
    AD["Admins"] -->|"HTTPS, allowed IPs only"| AP
    subgraph US["Chat server (existing EC2)"]
        UP["proxy (Caddy)"] --> UI["ui (Streamlit)"]
        UI --> A["api (FastAPI)<br/>chat, ingest, user login"]
        A --> R[("redis")]
    end
    subgraph AS["Admin server (new, small EC2)"]
        AP["admin-ui (Caddy)<br/>portal files, HTTPS"] -->|"/api/*"| AA["admin-api (FastAPI)<br/>admin login, users, audit log"]
    end
    A --> D[("PostgreSQL on RDS")]
    AA --> D
```

### Two servers, one codebase

| | Chat server | Admin server |
|---|---|---|
| Containers | `proxy`, `ui`, `api`, `redis` | `admin-ui`, `admin-api` |
| Who can reach it | Users | Allowed IP addresses only (security group) |
| Memory | About 3 GB for the models | Small: loads no models |
| Compose file | `deploy/compose.prod.yml` | `deploy/compose.admin.yml` |

- **Same image, different start command.** `admin-api` runs the `api` image with `rag_assistant.api.admin_main:app`, as `worker` already reuses it. It never builds `Application`, so no model, Chroma or Redis is loaded. The heavy libraries are already imported only when used.
- **Admin routes exist only on the admin API.** On the chat server `/api/v1/admin/*` is a 404, even for an admin.
- **They share only the database.** Neither server calls the other, so each keeps working when the other is down. Disabling a user still takes effect on that user's next chat request, because the chat API checks the database every time.
- **Separate logins.** Each server has its own `JWT_SECRET` and audience, and a session belongs to one of them (`auth_sessions.app`). A token from chat is refused by the admin API, and the other way round.
- **One origin per site.** The portal and the admin API share a host name, so no CORS is needed. In development, Vite's proxy does the same.
- **The API enforces every rule.** Hiding a button in the portal is only for convenience.
- **Rate limits on the admin API are kept in memory.** It is one process, and it has no Redis.
- **Redis and Chroma stay on the chat server.** Only the accounts, audit log and usage data move out: that is the data that cannot be rebuilt.

**What this does not protect:** both servers use the same database. Someone who controls the chat server could still tamper with sessions and passwords there. The limited database user below stops them from making themselves an admin directly, and the IP restriction keeps them out of the portal.

### Database host

| Environment | PostgreSQL runs | Notes |
|---|---|---|
| Development | A `postgres` container in `docker-compose.yml` | Same major version as production |
| CI | A `postgres` service container, like Redis today | Tests run on the real engine, not on SQLite |
| Production | Amazon RDS, single instance, same region and VPC as both servers | Not in the production Compose files |

**Rules**

- **Private:** `publicly_accessible = false`. Its security group accepts port 5432 only from the two servers' security groups. For maintenance, use an SSM tunnel through the admin server.
- **Encrypted:** storage encryption on, and `sslmode=verify-full` with the AWS certificate bundle in the API image.
- **Three database users**, none of them the RDS master user:

  | User | Used by | Can do |
  |---|---|---|
  | `rag_owner` | Migrations and `create-admin`, from the admin server | Owns the tables |
  | `rag_admin` | `admin-api` | Read and write rows; only insert and read in `audit_logs` |
  | `rag_chat` | `api` | What login, sessions and usage need; only insert in `audit_logs`. **Cannot create users or change `role` or `is_active`** |

- **Secrets:** each server's `DATABASE_URL` goes in its own `/opt/rag/.env`, like the other secrets, never in git. RDS creates and stores the master password in AWS Secrets Manager, so it is not in the Terraform state.
- **Few, short connections:** a small pool with `pool_pre_ping` and a connect timeout. Give the connection back **before** the LLM call. A chat can take minutes, and a few chats holding connections would block every login.
- **Database down means no access:** every request checks the user and session, so chat stops too (503, `database_unavailable`). `/ready` checks the database; `/health` does not, so Docker doesn't restart a healthy API.
- **Deletion protection** on, with a final snapshot, so `terraform destroy` can't silently remove the accounts.

## 5. Browser login

The chat API keeps the JSON endpoints in auth.md, for the Streamlit server, CLI and scripts. The admin API has these instead, for the portal. Both use the same `auth/service.py`.

| Endpoint | Does |
|---|---|
| `POST /api/v1/auth/browser/login` | Checks email and password. Returns the access token in JSON and sets the refresh cookie |
| `POST /api/v1/auth/browser/refresh` | Reads the cookie, rotates it, returns a new access token |
| `POST /api/v1/auth/browser/logout` | Revokes the session and clears the cookie |

**Rules**

- Cookie: `HttpOnly; Secure; SameSite=Strict; Path=/api/v1/auth/browser`. The refresh token never appears in a JSON body here.
- These three endpoints reject a request whose `Origin` header is missing or is not `ADMIN_ORIGIN`. All other endpoints need the `Authorization` header, which another site cannot make the browser send.
- The access token lives in a JavaScript variable, never in `localStorage`. After a page reload the portal calls `refresh`.
- **One refresh at a time, across tabs** (Web Locks API). Two tabs sending the same refresh token look like theft, and auth.md then revokes the whole session.
- If a reload cuts off a refresh response, the next refresh counts as reuse and the admin logs in again. Accepted.
- The proxy sends a strict Content-Security-Policy. A script injected into the page could still act as the admin while the page is open, whichever token storage is used.
- Only admins can log in here. A normal user gets the same generic 401 as a wrong password.

## 6. Data model

auth.md §5 defines `users`, `auth_sessions`, `refresh_tokens`, `password_reset_tokens` and `documents`. This plan adds:

```text
users                      + full_name TEXT NULL
                           + INDEX(created_at)

auth_sessions              + ip TEXT NULL
                           + user_agent TEXT NULL (cut to 300 characters)
                           + app TEXT NOT NULL CHECK(app IN ('chat','admin'))

password_reset_tokens      + purpose TEXT NOT NULL CHECK(purpose IN ('setup','reset'))
                             -- setup: 24 h, reset: 30 min

audit_logs                 -- only ever inserted
  id UUID PK | created_at, INDEX
  actor_id FK users ON DELETE RESTRICT NULL, INDEX    -- NULL = the CLI
  action TEXT NOT NULL
  target_type TEXT NOT NULL | target_id TEXT NULL | INDEX(target_type, target_id)
  changes JSON NOT NULL                                -- {"role": ["user", "admin"]}
  ip TEXT NULL | request_id TEXT NULL

usage_events               -- M8, one row per chat request
  id UUID PK | created_at, INDEX | user_id FK users, INDEX(user_id, created_at)
  model TEXT | outcome TEXT | cache_hit BOOL
  llm_calls INT | input_tokens INT NULL | output_tokens INT NULL   -- NULL = not reported
```

A new account stores the hash of a random password nobody has seen, so `password_hash` stays `NOT NULL` and login fails until the user sets one.

### Account status

Two independent facts instead of one status column:

| Shown in the portal | Stored as | Set by | Ends |
|---|---|---|---|
| Active | `is_active = 1` | Admin | When disabled |
| Disabled | `is_active = 0` | Admin | When an admin re-enables it |
| Locked (a badge, next to either status) | `locked_until` in the future | 5 failed logins | By itself after 15 min, or by a password reset |

With a single status column, unlocking a disabled account could turn it back on by mistake.

## 7. Admin rules

1. Every admin endpoint declares `require_permission(...)`. A test fails if one doesn't.
2. **Disable, role change and email change end all the user's sessions**, in the same transaction as the change.
3. **The last active admin** cannot be disabled or demoted (409). The check first locks the active admin rows, in `id` order (`SELECT ... FOR UPDATE`), in the same transaction as the update. Otherwise two admins demoting each other at the same moment could both pass the check.
4. **The audit row commits with the change**: both or neither. A request that changes nothing writes no row.
5. An ingest job goes to Redis, not PostgreSQL, so the two can't share a transaction. Write `CORPUS_INGEST_REQUESTED` first, then queue the job. The row means "requested", not "done".
6. Audit rows never hold passwords, hashes or tokens. No endpoint edits or deletes them.
7. Setup and reset tokens are shown once, with `Cache-Control: no-store`. Issuing one cancels the user's earlier ones.
8. Request bodies use `extra="forbid"`.

**Audited actions:** `USER_CREATED`, `USER_UPDATED`, `USER_DISABLED`, `USER_ENABLED`, `USER_ROLE_CHANGED`, `SESSION_REVOKED`, `PASSWORD_RESET_ISSUED`, `CORPUS_INGEST_REQUESTED`.

`request_id` may come from the client's `X-Request-ID` header: use it to find logs, not as proof.

## 8. Admin API

All under `/api/v1/admin`, served only by the admin API, with the existing error format. Its contract is a separate file, `docs/openapi-admin.json`, tested like `docs/openapi.json`. This table replaces the `/api/admin/*` rows in auth.md §6.

| Method and path | Permission | Notes |
|---|---|---|
| `GET /users` | `users:manage` | `q` (email or name), `role`, `is_active`, `sort` (`created_at`, `last_login_at`, `-` for descending), `limit`, `offset` |
| `POST /users` | `users:manage` | `{email, full_name?, role}` → 201 with the user and a setup token. 409 on a duplicate email |
| `GET /users/{id}` | `users:manage` | Profile, role, status, `locked_until`, last login |
| `PATCH /users/{id}` | `users:manage` | `{full_name?, email?, role?, is_active?}`. 409 for a duplicate email or the last admin |
| `POST /users/{id}/password-reset` | `users:manage` | 201 with a reset token. Ends all sessions and replaces the password with a random one |
| `GET /users/{id}/sessions` | `users:manage` | Start, last use, expiry, IP address, user agent, revoke reason |
| `DELETE /users/{id}/sessions/{session_id}` | `users:manage` | 204 |
| `DELETE /users/{id}/sessions` | `users:manage` | End all sessions → 204 |
| `GET /audit-logs` | `audit:read` | `actor_id`, `action`, `target_id`, `from`, `to`, `limit`, `offset`; newest first |
| `GET /usage` | `usage:read` | M8. `from`, `to`, `user_id?`: daily totals |

**Lists** return `{"items": [...], "total": 42, "limit": 50, "offset": 0}`, with `limit` at most 100 and `id` as the last sort key, so rows with equal values keep a stable order. Offset paging is fine for hundreds of users. Switch the audit log to cursor paging if it grows large.

**Error codes to add:** `invalid_credentials`, `not_authenticated`, `permission_denied`, `origin_not_allowed`, `invalid_token` (setup or reset), `user_not_found`, `session_not_found`, `email_taken`, `last_admin`, `database_unavailable`.

## 9. Portal

**Stack:** Vite, React, TypeScript, Tailwind CSS, shadcn/ui, React Router, TanStack Query, React Hook Form, Zod. TypeScript types are generated from `docs/openapi-admin.json`, and CI fails if they are out of date.

| Screen | Contents |
|---|---|
| Login | Email and password; one message for every failure |
| Set password | For admins: paste the setup or reset token and choose a password. The token is never put in a URL. Normal users can't reach the portal, so **Streamlit has the same form for them** |
| Users | Table with search, filters, sorting and paging; "New user" |
| User detail | Profile, role, status, sessions, this user's audit entries |
| Audit log | Table with filters; each row expands to show before and after |
| Usage (M8) | Totals and a daily chart; date range and user filters |

- Every table has loading, empty and error states. Errors show the `request_id`.
- Disable, role change, ending sessions and password reset ask for confirmation and say what will happen ("Ends 3 active sessions").
- A token dialog says the token won't be shown again, and has a copy button.
- Build shared components when a second screen needs them.

## 10. Code layout

```text
src/rag_assistant/
├── api/main.py                # chat API: no admin routes
├── api/admin_main.py          # admin API: NEW app, builds no Application
├── api/routes/admin.py        # users, sessions, audit log (split if it grows)
├── api/routes/auth.py         # auth.md's endpoints (chat API)
├── api/routes/browser_auth.py # cookie login (admin API)
├── auth/                      # auth.md §7; framework-free
├── db/
│   ├── models.py              # + AuditLog, UsageEvent
│   ├── users.py               # list, search, update, last-admin check
│   └── audit.py               # record(session, ...), list
migrations/
admin-ui/
├── src/{api,components,pages}/
├── Caddyfile
└── Dockerfile                 # builds the portal; Caddy serves it
deploy/
├── compose.prod.yml           # chat server
└── compose.admin.yml          # admin server
```

`tests/test_architecture.py` already fails if anything outside `api/` imports FastAPI. Today `api/dependencies.py` imports `Application`, so the login and permission dependencies need a module of their own that the admin API can import without it.

**New settings, besides auth.md's:** `ADMIN_ORIGIN`, `SETUP_TOKEN_HOURS=24`.

## 11. Milestones

Each milestone is one or more pull requests. It is done when `ruff`, `pyright` and `pytest` (coverage at least 85%) pass and its "Done when" is true.

```mermaid
flowchart TD
    M1["M1 Database"] --> M2["M2 Login and permissions"]
    M2 --> M3["M3 Refresh and browser login"]
    M3 --> M4["M4 Admin API and audit log"]
    M4 --> M5["M5 Login protection"]
    M5 --> M6["M6 Portal"]
    M6 --> M7["M7 HTTPS and deploy"]
    M7 --> M8["M8 Usage"]
    M2 --> I["Retrieval isolation, then private documents<br/>auth.md phases 6 and 7"]
```

> **Do not push a release tag between M2 and M7.** A tag deploys to AWS automatically, and passwords must not travel over plain HTTP.

### M1. Database (auth.md phase 1)

- [ ] PostgreSQL 17 in `docker-compose.yml` and as a CI service
- [ ] Engine and connection pool, `User` with `full_name`, `AuditLog`, Alembic, first migration
- [ ] `local-rag create-admin`, which writes an audit row with no actor
- [ ] The three database users from section 4
- [ ] `/ready` checks the database

**Done when** migrations run up and down on an empty database, `create-admin` works in Docker, `rag_chat` is refused when it changes a role, and neither app user can change an audit row.

### M2. Login and permissions (auth.md phase 2)

- [ ] Login, logout, `current_principal`, `require_permission`, the session check on every request
- [ ] Bearer tokens replace API keys on every existing route, including the deprecated `/api/...` paths
- [ ] `POST /ingest` needs `corpus:manage` and is audited
- [ ] A v1-only router tuple, included in `_known_routes()`
- [ ] Streamlit login form (tokens stay in the UI server's session state); `tools/load_test.py` logs in
- [ ] ADR for the contract exception

**Done when** a test walks every route and gets 401 without a token (except the public ones), a `user` gets 403 on ingest, and chatting from Streamlit works after login.

### M3. Refresh and browser login (auth.md phase 3)

- [ ] Refresh rotation, reuse detection, logout everywhere, cleanup command
- [ ] Streamlit refreshes its tokens
- [ ] `admin_main.py` with the three browser endpoints, cookie and `Origin` checks
- [ ] Sessions tied to one app, with separate JWT secrets

**Done when** replaying an old refresh token ends the session, a wrong or missing `Origin` is refused, no browser response body contains a refresh token, and each API refuses the other's tokens.

### M4. Admin API and audit log (auth.md phase 4, plus part of 5)

- [ ] Every endpoint in section 8 except `/usage`
- [ ] Setup and reset tokens with `POST /api/v1/auth/password-reset` on both APIs, and a set-password form in Streamlit
- [ ] The rules in section 7
- [ ] `GET /api/v1/users/me`

**Done when** these pass:

- [ ] Every admin endpoint is a 404 on the chat API, and needs its permission on the admin API
- [ ] Starting the admin API loads neither torch nor chromadb
- [ ] A disabled user's current access token gets 401 on the next request
- [ ] Two simultaneous demotions leave one active admin
- [ ] If the audit insert fails, the change is rolled back
- [ ] No response or audit row contains a password, hash or token, except the one response that issues a token

### M5. Login protection (rest of auth.md phase 5)

- [ ] Per-IP limit on `/auth/*`, per-account lock, equal timing for unknown accounts
- [ ] Change your own password

**Done when** the sixth attempt after five failures gets 401 even with the correct password, and the message is the same for unknown, locked and disabled accounts.

### M6. Portal

- [ ] App shell, login, set password, protected routes, refresh lock
- [ ] Users, user detail, audit log
- [ ] `admin-ui` and `admin-api` in `docker-compose.yml`; `npm run dev` for daily work
- [ ] CI job: type-check, lint, test, build, generated types up to date

**Done when** a browser test logs in, creates a user, sets that user's password, disables them and finds each admin action in the audit log. Two tabs refreshing together stay logged in.

### M7. HTTPS and deploy

- [ ] Admin server in Terraform: its own security group, open only to allowed IP addresses, and its own instance role without Bedrock access
- [ ] RDS in Terraform (`infra/rds.tf`), following the rules in section 4
- [ ] Two host names (for example `chat.` and `admin.`), each with a fixed IP address (a server's public IP changes when it is stopped and started)
- [ ] Chat server: a `proxy` container (Caddy) in front of Streamlit; close ports 8000 and 8501 in `infra/network.tf`, and publish 8000 on `127.0.0.1` only (the release workflow's health check runs on the server)
- [ ] Admin server: `deploy/compose.admin.yml` with `admin-ui` and `admin-api`
- [ ] Certificates: the admin server is closed to the internet, so it needs a DNS check. The chat server can use the default check if ports 80 and 443 are public
- [ ] Uvicorn trusts forwarded addresses only from the proxy. Otherwise the audit log and per-IP limits see the proxy's address, or one a client made up
- [ ] Release workflow, in order: `alembic upgrade head` once from the admin server, then deploy the chat server, then the admin server. The deploy role in `infra/github_oidc.tf` allows one server today: add the second
- [ ] Publish the `admin-ui` image in `release.yml`
- [ ] RDS automated backups kept 7 days, and **one tested restore** into a new instance
- [ ] auth.md phase 9: trim `/health` and `/ready`, security event logs, README

**Done when** the portal works over HTTPS, plain HTTP redirects, ports 8000 and 8501 are closed, the portal can't be reached from an IP address that isn't allowed, each server works while the other is stopped, the database can't be reached from the internet, and a restored backup lets an admin log in.

### M8. Usage

- [ ] Return token usage from `from_converse()`, as Ollama's client already does
- [ ] Add up tokens over every LLM call in a chat, and write one `usage_events` row, including for failed chats
- [ ] A failed usage write logs a warning and never fails the chat
- [ ] `GET /usage` and the Usage screen

**Done when** a chat with two LLM calls records the sum of both, a cache hit records zero calls, and no row contains question or answer text.

Request rates, latency, queue health and embedding time stay in Grafana. The portal covers only what is per user.

### Retrieval isolation and private documents (auth.md phases 6 to 8)

The portal doesn't need these, so they can follow M2 in parallel. **Private uploads must not ship before phase 6.** Search and the shared answer cache don't track owners today, so one user's content could reach another. Until then everyone searches only the shared documents.

## 12. Main risks

| Risk | What limits it |
|---|---|
| An admin account is stolen | Portal reachable only from allowed IP addresses, HTTPS, 15 min access tokens, HttpOnly cookie, login lock, audit log. MFA is the real fix and is not in v1 |
| All admins are locked out | Last-admin check; `local-rag create-admin` works from the admin server |
| Database lost or damaged | Automated backups, deletion protection and a tested restore (M7) |
| Database down or unreachable | Chat and admin both stop: it is the one part they share. Accepted: a standby copy (Multi-AZ) roughly doubles its cost |
| The two servers run different versions during a deploy | Every migration must work with the previous release's code |
| Connections run out under load | Small pool, short transactions, no connection held during an LLM call |
| The database keeps costing money when the servers are stopped | Stop it too. AWS starts a stopped RDS instance again after 7 days |
| A migration breaks a release | Back up first; add new columns before using them, and drop old ones a release later |
| Audit log shows the wrong IP | Forwarded-address setting (M7). Calls through Streamlit show the UI server's address |
