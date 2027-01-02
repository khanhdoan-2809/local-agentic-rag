# Admin Portal: implementation plan

Status: 2026-12-31. **All code is written: M0 to M6, the release files of M7, and M8.** It was tested locally only. Nothing is applied to AWS, and the CI jobs that are new have not run on GitHub yet. What is left is steps 2 to 4 of M7: buy a domain, create the servers and the database, release, and try a backup. The README describes them under *Deploy to AWS*.

This plan builds on [auth.md](auth.md). auth.md stays the design for identity: users, passwords, tokens, permissions and data isolation. This file covers what the portal adds, and the order to build both. **Where the two disagree, [section 3](#3-changes-to-authmd) wins.**

## 1. Goal and scope

A separate web app where an admin can:

- see, create, edit, disable and re-enable user accounts
- change a user's role
- end a user's sessions and issue a password reset token
- see who changed what (audit log)
- see how much each user uses the platform (after the first release)

**First release (MVP):** milestones M0 to M7 below. Usage analytics is M8.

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
| SQL database, ORM | None |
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
| C11 | Login lock | One failure counter per account | **One per server**: `locked_until` for chat, `admin_locked_until` for the portal | Chat login is much easier to reach. With one counter, anyone who knows an admin's email could lock them out of the portal with five wrong passwords on chat, again and again |
| C12 | Client IP address | Trust forwarded addresses only from the proxy | **Trust them only from the container that calls each API**: `ui` for chat, `admin-ui` for the portal. Streamlit passes on the browser's address | Every chat login reaches the API from Streamlit. Without this, all users share one per-IP limit, and ten login requests a minute from anyone would block login and token refresh for everyone |

### Consequences for the API contract

Moving `/api/v1` from API keys to bearer tokens is a breaking change, which ADR 0001 says needs a new prefix. All clients are ours (auth.md A2), so this plan makes a **one-time exception** and records it in a new ADR in M2. `ErrorCode.INVALID_API_KEY` stays in the enum, unused, because codes are never removed within v1.

### Please confirm

- **Amazon RDS (C1)** as the database host. It is the natural fit because everything else is on AWS. It adds a monthly cost: M0 records the current Singapore price.
- **Setup tokens (C5).** The cost is one extra step: the admin passes the token to the user outside the app.
- **The contract exception** above.
- **The second server (C10).** It adds a monthly cost (server, disk, public IPv4 address): M0 records the price.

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

- **Same image, different start command.** `admin-api` runs the `api` image with `rag_admin.api:app`, as `worker` already reuses it. It never imports the user project, so no model, Chroma or Redis is loaded. The heavy libraries are already imported only when used.
- **Admin routes exist only on the admin API.** On the chat server `/api/v1/admin/*` is a 404, even for an admin.
- **They share only the database.** Neither server calls the other, so each keeps working when the other is down. Disabling a user still takes effect on that user's next chat request, because the chat API checks the database every time.
- **The chat API is not public.** *(Changed on 2027-01-02: the chat page now runs in the browser and calls `/api/v1` itself, see [ADR 0004](../adr/0004-chat-page-in-the-browser.md).)* Only Streamlit calls it. To ingest documents or run a script against production, open an SSM tunnel to port 8000 on the chat server. Or log in to the chat page as an admin and use **Nạp tài liệu**.
- **Separate logins.** Each server has its own `JWT_SECRET` and audience, and a session belongs to one of them (`auth_sessions.app`). A token from chat is refused by the admin API, and the other way round.
- **One origin per site.** The portal and the admin API share a host name, so no CORS is needed. In development, Vite's proxy does the same.
- **The API enforces every rule.** Hiding a button in the portal is only for convenience.
- **Rate limits on the admin API are kept in memory.** It is one process, and it has no Redis.
- **Redis and Chroma stay on the chat server.** Only the accounts, audit log and usage data move out: that is the data that cannot be rebuilt.

**What this does not protect:** both servers use the same database. Someone who controls the chat server could still tamper with sessions and passwords there. The limited database user below stops them from making themselves an admin directly, and the IP restriction keeps them out of the portal. Someone with root on the admin server can read the `rag_admin` login stored there.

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
  | `rag_owner` | You, by hand: the tables, the rights and the first admin | Owns the tables |
  | `rag_admin` | `admin-api` | Read and write rows; only insert and read in `audit_logs` |
  | `rag_chat` | `api` | What login, sessions and usage need; only insert in `audit_logs`. **Cannot create users or change `role`, `is_active`, a password or the portal's login lock.** For passwords it calls two functions that check the request themselves (`deploy/create-tables.sql`) |

- **Secrets:** each server's `DATABASE_URL` goes in its own `/opt/rag/.env`, like the other secrets, never in git. RDS creates and stores the master password in AWS Secrets Manager, so it is not in the Terraform state.
- **The owner login never reaches a server.** You use it by hand and keep its password in your password manager. With it, a hacked admin API could rewrite the audit log.
- **No migration tool, and no code that creates tables.** You run `deploy/create-tables.sql` by hand as `rag_owner`. It is safe to run again: it adds missing tables, columns and rights, but never changes an existing column. That needs an `ALTER TABLE` by hand. `tests/test_create_tables.py` checks that the script and `db/models.py` agree.
- **The first admin is added by hand,** with SQL as `rag_owner`. No code creates an admin outside the admin API.
- **Few, short connections:** a small pool with `pool_pre_ping` and a connect timeout. Give the connection back **before** the LLM call. A chat can take minutes, and a few chats holding connections would block every login.
- **Database down means no access:** every request checks the user and session, so chat stops too (503, `database_unavailable`). `/ready` checks the database; `/health` does not, so Docker doesn't restart a healthy API.
- **Deletion protection** on, with a final snapshot. `prevent_destroy` in `infra/rds.tf` also makes Terraform refuse while planning, before it deletes anything.

## 5. Browser login

The chat API keeps the JSON endpoints in auth.md, for the Streamlit server and for scripts (in production, through the SSM tunnel in section 4). The admin API has these instead, for the portal. Both use the same `auth/service.py`.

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
- If a reload cuts off a refresh, sending the old cookie again too early counts as reuse. So the portal waits up to 2 seconds for the cut-off refresh. If its response is lost anyway, the admin logs in again. Accepted.
- The proxy sends a strict Content-Security-Policy. A script injected into the page could still act as the admin while the page is open, whichever token storage is used.
- Only admins can log in here. A normal user gets the same generic 401 as a wrong password.

## 6. Data model

auth.md §5 defines `users`, `auth_sessions`, `refresh_tokens`, `password_reset_tokens` and `documents`. This plan adds:

```text
users                      + full_name TEXT NULL
                           + INDEX(created_at)
                           + admin_failed_login_count INT NOT NULL DEFAULT 0
                           + admin_locked_until TIMESTAMPTZ NULL
                             -- auth.md's failed_login_count and locked_until: chat only

auth_sessions              + ip TEXT NULL
                           + user_agent TEXT NULL (cut to 300 characters)
                           + app TEXT NOT NULL CHECK(app IN ('chat','admin'))

password_reset_tokens      + purpose TEXT NOT NULL CHECK(purpose IN ('setup','reset'))
                             -- setup: 24 h, reset: 30 min

audit_logs                 -- only ever inserted
  id UUID PK | created_at, INDEX
  actor_id FK users ON DELETE RESTRICT NULL, INDEX    -- NULL = not a user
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
| Active | `is_active = true` | Admin | When disabled |
| Disabled | `is_active = false` | Admin | When an admin re-enables it |
| Locked in chat, or locked in the portal (a badge, next to either status) | `locked_until` or `admin_locked_until` in the future | 5 failed logins on that server | By itself after 15 min, or by a password reset |

With a single status column, unlocking a disabled account could turn it back on by mistake.

## 7. Admin rules

1. Every admin endpoint declares `require_permission(...)`. A test fails if one doesn't.
2. **Disable, role change and email change end all the user's sessions**, in the same transaction as the change.
3. **The last active admin** cannot be disabled or demoted (409). The check first locks the active admin rows, in `id` order (`SELECT ... FOR UPDATE`), in the same transaction as the update. Otherwise two admins demoting each other at the same moment could both pass the check.
4. **The audit row commits with the change**: both or neither. A request that changes nothing writes no row.
5. An ingest job goes to Redis, not PostgreSQL, so the two can't share a transaction. Write `CORPUS_INGEST_REQUESTED` first, then queue the job. The row means "requested", not "done".
6. Audit rows never hold passwords, hashes or tokens. No endpoint edits or deletes them.
7. Setup and reset tokens are shown once, with `Cache-Control: no-store`. Issuing one cancels the user's earlier ones and clears both login locks. Using one clears the lock on the server where it is used.
8. Request bodies use `extra="forbid"`.

**Audited actions:** `USER_CREATED`, `USER_UPDATED`, `USER_DISABLED`, `USER_ENABLED`, `USER_ROLE_CHANGED`, `SESSION_REVOKED`, `PASSWORD_RESET_ISSUED`, `CORPUS_INGEST_REQUESTED`.

`request_id` may come from the client's `X-Request-ID` header: use it to find logs, not as proof.

## 8. Admin API

All under `/api/v1/admin`, served only by the admin API, with the existing error format. Its contract is a separate file, `docs/openapi-admin.json`, tested like `docs/openapi.json`. This table replaces the `/api/admin/*` rows in auth.md §6.

| Method and path | Permission | Notes |
|---|---|---|
| `GET /users` | `users:manage` | `q` (email or name), `role`, `is_active`, `sort` (`created_at`, `last_login_at`, `-` for descending), `limit`, `offset` |
| `POST /users` | `users:manage` | `{email, full_name?, role}` → 201 with the user and a setup token. 409 on a duplicate email |
| `GET /users/{id}` | `users:manage` | Profile, role, status, `locked_until`, `admin_locked_until`, last login |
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

Since 2026-12-28 the admin and the user side are two projects in this repository. They share only `rag_shared`.

```text
src/rag_admin/                 # admin project: imports nothing from rag_assistant
├── api/main.py                # admin API
├── api/routes/                # users and sessions, audit log, usage, own account, cookie login
├── cli.py                     # local-rag-admin: auth cleanup
├── config.py                  # ADMIN_ORIGIN and the few other settings it needs
├── users.py                   # list, search, update, last-admin check
└── sessions.py, audit_logs.py, usage.py
src/rag_assistant/             # user project: no admin routes
└── api/routes/auth.py         # auth.md's endpoints
src/rag_shared/
├── api/                       # error format, versions, login bodies, request logs
├── auth/                      # auth.md §7; framework-free
└── db/
    ├── models.py              # + AuditLog, UsageEvent
    └── audit.py               # record(...): chat's /ingest writes to it too
admin-ui/
├── src/{api,components,pages}/
├── Caddyfile
└── Dockerfile                 # builds the portal; Caddy serves it
deploy/
├── compose.prod.yml           # chat server
├── compose.admin.yml          # admin server
├── create-tables.sql          # tables and each user's rights, run by hand
└── deploy.sh                  # install a release, or go back
```

`tests/test_architecture.py` fails if the two projects import each other, or if anything outside an `api/` folder imports FastAPI. The chat API's login and permission dependencies import `Application`, so the ones M4 needs go in `rag_admin/api/dependencies.py`; move what is the same to `rag_shared/api/`.

**New settings, besides auth.md's:** `ADMIN_ORIGIN`, `SETUP_TOKEN_HOURS=24`, `LOGIN_RATE_LIMIT_PER_MINUTE=10`, and Uvicorn's own `FORWARDED_ALLOW_IPS` (C12).

## 11. Milestones

Each milestone is one or more pull requests. It is done when `ruff`, `pyright` and `pytest` (coverage at least 85%) pass and its "Done when" is true.

```mermaid
flowchart TD
    M0["M0 Infrastructure code<br/>written, not applied"] --> M1["M1 Database"]
    M1 --> M2["M2 Login and permissions"]
    M2 --> M3["M3 Refresh and browser login"]
    M3 --> M4["M4 Admin API and audit log"]
    M4 --> M5["M5 Login protection"]
    M5 --> M6["M6 Portal"]
    M6 --> M7["M7 Go live<br/>apply and deploy"]
    M7 --> M8["M8 Usage"]
    M2 --> I["Retrieval isolation, then private documents<br/>auth.md phases 6 and 7"]
```

> **Do not push a release tag once M2 is on `master`, until M7.** A tag deploys to AWS automatically. From M2 the app needs a database that production doesn't have yet, and passwords would travel over plain HTTP. If production needs releases in that time, collect M2 to M6 on one branch and merge it in M7.

### M0. Infrastructure code (written, not applied)

Everything here is code and local containers. Nothing is created in AWS, or billed, until someone runs `terraform apply`. That is planned for M7.

**AWS, in Terraform**

- [x] `infra/rds.tf`: PostgreSQL 17, its subnet group and security group, following the rules in section 4, with automated backups kept 7 days
- [x] `infra/admin.tf`: the admin server, its own security group (open only to allowed IP addresses), and its own instance role without Bedrock access
- [x] A fixed IP address for each server (a server's public IP changes when it is stopped and started)
- [x] Let the deploy role in `infra/github_oidc.tf` send commands to the admin server too
- [x] The chat server's security group: ports 80 and 443 open to everyone, 8000 and 8501 closed
- [x] The current Singapore prices, and the smallest sizes that should work. On-demand, from the AWS price list, December 2026, running all the time (730 hours):

  | Item | Size | Per month |
  |---|---|---|
  | Database | `db.t4g.micro`: 2 vCPU, 1 GB | $18.25 |
  | Database disk | 20 GB gp3, the smallest RDS offers | $2.76 |
  | Master password in Secrets Manager | one secret | $0.40 |
  | Admin server | `t3a.micro`: 2 vCPU, 1 GB | $8.61 |
  | Admin server disk | 10 GB gp3 | $0.96 |
  | Admin server IPv4 address | one | $3.65 |
  | **Added in M7** | | **about $35** |

  The chat server's fixed address costs the same as the changing one it has now, but is also billed while the server is stopped. If 1 GB of memory is too little for the admin server, `admin_instance_type = "t3a.small"` (2 GB) costs about $8.60 more. Its disk can be made bigger later, but never smaller.

**Local and CI**

- [x] PostgreSQL 17 in `docker-compose.yml`, on `127.0.0.1` only, and as a CI service
- [x] One script, `deploy/create-db-users.sql`, that creates the three database users from section 4. The same script runs locally, in CI and on RDS

**Decide, but don't buy yet**

- [ ] The domain and the two host names (for example `chat.` and `admin.`), and who hosts its DNS

**Until M7, don't run `terraform apply` at all.** It closes the ports chat uses today, before the proxy exists, and starts the monthly cost. If your IP address changes, allow the new one by hand in the AWS console.

**Rules for the Terraform change**

- Don't rename existing resources or add `count` to them: Terraform could then destroy and recreate the running server.
- Leave `deploy/compose.prod.yml` and `release.yml` alone until M7. The next release tag would deploy whatever they contain.

**Done when**

- [ ] CI passes `terraform fmt`, `terraform validate` and `terraform test`. The tests check the database settings and the open ports against a fake AWS
- [ ] `terraform plan` only adds resources, and updates the deploy role and the chat server's security group. It destroys and replaces nothing
- [x] `docker compose up` starts PostgreSQL, and each of the three users can log in

`terraform plan` only reads from AWS.

### M1. Database (auth.md phase 1)

- [x] Engine and connection pool, `User` with `full_name`
- [x] `/ready` checks the database. `DATABASE_URL` is optional until M2: without it, the app runs as before

The rights of each database user come in M2 and the audit log in M4, when something uses them. Until then, `rag_admin` and `rag_chat` cannot read or change any table.

**Done when** the tests save and read a user on a real PostgreSQL, and `rag_chat` and `rag_admin` are refused on that table.

### M2. Login and permissions (auth.md phase 2)

- [ ] Tables, the rights of `rag_chat` and the first admin: set up by hand as `rag_owner`, not by the code
- [x] Login, logout, `current_principal`, `require_permission`, the session check on every request
- [x] Bearer tokens replace API keys on every existing route, including the deprecated `/api/...` paths
- [x] `POST /ingest` needs `corpus:manage`
- [x] A v1-only router tuple, included in `_known_routes()`
- [x] Streamlit login form (tokens stay in the UI server's session state); `tools/load_test.py` takes an access token
- [x] ADR for the contract exception ([ADR 0002](../adr/0002-login-replaces-api-keys.md))

**Done when** a test walks every route and gets 401 without a token (except the public ones), a `user` gets 403 on ingest, `rag_chat` is refused when it changes a role, and chatting from Streamlit works after login.

### M3. Refresh and browser login (auth.md phase 3)

- [x] Refresh rotation, reuse detection, logout everywhere, cleanup command
- [x] Streamlit refreshes its tokens
- [x] The admin API (`rag_admin`) with the three browser endpoints, cookie and `Origin` checks
- [x] Sessions tied to one app, with separate JWT secrets
- [x] The `refresh_tokens` table and its rights in the local database: set up by hand as `rag_owner`, not by the code

**Done when** replaying an old refresh token ends the session, a wrong or missing `Origin` is refused, no browser response body contains a refresh token, and each API refuses the other's tokens.

### M4. Admin API and audit log (auth.md phase 4, plus part of 5)

- [x] The `audit_logs` table and its rights. `POST /ingest` writes to it too
- [x] Every endpoint in section 8 except `/usage`
- [x] Setup and reset tokens with `POST /api/v1/auth/password-reset` on both APIs, and a set-password form in Streamlit
- [x] The rules in section 7
- [x] `GET /api/v1/users/me`

**Done when** these pass:

- [x] Every admin endpoint is a 404 on the chat API, and needs its permission on the admin API
- [x] Starting the admin API loads neither torch nor chromadb
- [x] A disabled user's current access token gets 401 on the next request
- [x] Two simultaneous demotions leave one active admin
- [x] If the audit insert fails, the change is rolled back
- [x] Neither `rag_admin` nor `rag_chat` can change or delete an audit row
- [x] No response or audit row contains a password, hash or token, except the one response that issues a token

### M5. Login protection (rest of auth.md phase 5)

- [x] Per-IP limit on `/auth/*`, equal timing for unknown accounts
- [x] Per-account lock, counted separately for chat and the portal (C11)
- [x] Streamlit copies the `X-Forwarded-For` it receives from the proxy onto its API calls (C12). In development there is no proxy, so the limit counts the UI server
- [x] Change your own password

**Done when** the sixth attempt after five failures gets 401 even with the correct password, and the message is the same for unknown, locked and disabled accounts. Tests also show that:

- [x] An admin locked in chat can still log in to the portal
- [x] Two browser addresses passed on by a trusted caller get separate limits
- [x] `X-Forwarded-For` from any other caller is ignored

### M6. Portal

- [x] App shell, login, set password, protected routes, refresh lock
- [x] Users, user detail, audit log
- [x] `admin-ui` and `admin-api` in `docker-compose.yml`; `npm run dev` for daily work
- [x] CI job: type-check, lint, test, build, generated types up to date

**Done when** a browser test logs in, creates a user, sets that user's password, disables them and finds each admin action in the audit log. Two tabs refreshing together stay logged in.

### M7. Go live (apply M0 and deploy)

This is where the monthly cost starts. Do the steps in this order: chat keeps working as today until step 2.

**1. Prepare the release**

- [ ] Buy the domain
- [x] Chat server: a `proxy` container (Caddy) in front of Streamlit in `deploy/compose.prod.yml`. Publish 8000 on `127.0.0.1` only (the release workflow's health check runs on the server), and stop publishing 8501
- [x] Admin server: `deploy/compose.admin.yml` with `admin-ui` and `admin-api`. There is no `db-setup`: the tables are created by hand with `deploy/create-tables.sql`
- [x] Certificates: the admin server is closed to the internet, so it needs a DNS check (Caddy with the Route 53 plugin; its role may write only that one record). The chat server can use the default check, because its ports 80 and 443 are public
- [x] Give `ui` a fixed address on its Compose network, and set the API's `FORWARDED_ALLOW_IPS` to it (C12). Otherwise the audit log and per-IP limits see that container's address, or one a client made up. `admin-ui` runs on the host's network, where it can use the server's role, so `admin-api` trusts the network's gateway address instead
- [x] `release.yml`: publish the `admin-ui` image. Then deploy the chat server, and after it the admin server. Remove old images on the admin server after each deploy: its disk is only 10 GB
- [x] Short gap on the chat server: update the API first and wait until it is healthy (`docker compose up -d --wait api`), then update the rest (`docker compose up -d`). Today a single `up -d` removes the old UI before the new API has started. In between, the old UI works with the new API, because `/api/v1` only gets additions
- [x] Automatic rollback on both servers: after a passed health check, copy the server's `compose.yml` to `compose.last-good.yml`. If a later release doesn't become healthy, put that file back and start it. The job still fails, so the release shows as failed and the admin server is not updated. The first release has nothing to go back to
- [x] Put these steps in `deploy/deploy.sh`, downloaded with the tag like `redis-enable-aof.sh`, so they can be tried locally. A release plus its rollback must fit in `executionTimeout` (30 min). If that grows, the job's own wait must grow with it, or two deploys can overlap (`deploy/deploy-over-ssm.sh`)
- [x] auth.md phase 9: trim `/health` and `/ready`, security event logs, README (its production ingest commands go through the SSM tunnel, and the "don't run `terraform apply`" note goes away)

**2. Create the servers and the database**

- [ ] Read the plan, then `terraform apply`. It closes ports 8000 and 8501, so no password is ever sent over plain HTTP. **Chat is unavailable from here until step 3 finishes**
- [ ] Point the two host names at the fixed addresses (`terraform output`)
- [ ] Create the three database users and the tables on RDS, and each server's `/opt/rag/.env`. The owner's password stays off the servers

**3. Release**

- [ ] Push the release tag, then add the first admin by hand, as `rag_owner`

**4. Check the backups**

- [ ] **One tested restore** of an RDS backup into a new instance, then delete that instance

**Done when** the portal works over HTTPS, plain HTTP redirects, ports 8000 and 8501 are closed, the portal can't be reached from an IP address that isn't allowed, each server works while the other is stopped, the database can't be reached from the internet, and a restored backup lets an admin log in. Also:

- [ ] A chat session and a portal session both show the browser's IP address, not a container's
- [x] The `rag_owner` login is not in the environment of `admin-api`: it is on neither server
- [ ] An ingest started through the SSM tunnel finishes
- [x] In a local trial of `deploy/deploy.sh`, with the server's Compose version, a working release interrupts the UI for only a few seconds
- [x] In the same trial, a release whose API never becomes healthy ends with the previous version running and the script failed

### M8. Usage

- [x] Return token usage from `from_converse()`, as Ollama's client already does
- [x] Add up tokens over every LLM call in a chat, and write one `usage_events` row, including for failed chats
- [x] A failed usage write logs a warning and never fails the chat
- [x] `GET /usage` and the Usage screen

**Done when** a chat with two LLM calls records the sum of both, a cache hit records zero calls, and no row contains question or answer text.

Request rates, latency, queue health and embedding time stay in Grafana. The portal covers only what is per user.

### Retrieval isolation and private documents (auth.md phases 6 to 8)

The portal doesn't need these, so they can follow M2 in parallel. **Private uploads must not ship before phase 6.** Search and the shared answer cache don't track owners today, so one user's content could reach another. Until then everyone searches only the shared documents.

## 12. Main risks

| Risk | What limits it |
|---|---|
| An admin account is stolen | Portal reachable only from allowed IP addresses, HTTPS, 15 min access tokens, HttpOnly cookie, login lock, audit log. MFA is the real fix and is not in v1 |
| All admins are locked out | Last-admin check; a portal lock that chat logins can't trigger (C11); you can unlock or add an admin by hand, as `rag_owner` |
| Someone locks a user out of chat on purpose | The lock ends after 15 min, and the per-IP limit slows down locking many accounts. Accepted |
| Database lost or damaged | Automated backups, deletion protection (M0) and a tested restore (M7) |
| Database down or unreachable | Chat and admin both stop: it is the one part they share. Accepted: a standby copy (Multi-AZ) roughly doubles its cost |
| Someone runs `terraform apply` before M7 | It cuts off chat and starts the monthly cost. Only the warnings in the README and in M0 prevent it. To get chat back, finish the steps in the README, or open the two ports again by hand |
| `terraform destroy` after going live | `prevent_destroy` on the database makes the whole plan fail, so nothing is deleted |
| The two servers run different versions during a deploy | A change to the tables must also work with the previous release's code |
| A new release doesn't start | The deploy goes back to the last version that worked (M7). That doesn't bring back `.env`, the index or the database. A release that starts but can't chat is not noticed: the check is `/health` |
| Every release interrupts chat | The API is updated first, the UI only after it (M7). Accepted: chat fails while the API restarts, for up to 2 min longer if a chat or an ingest job is still running, and users log in again, because Streamlit keeps their tokens in memory. No gap at all needs two copies of the API: more memory than the server has, and only one process may write to Chroma |
| Connections run out under load | Small pool, short transactions, no connection held during an LLM call |
| The database keeps costing money when the servers are stopped | Stop it too. AWS starts a stopped RDS instance again after 7 days |
| A table changes after going live | `create-tables.sql` adds a new column or table. For anything else, back up, then run `ALTER TABLE` by hand before the release. If this happens often, add a migration tool then |
| The audit log or per-IP limits use the wrong IP address | Each API trusts forwarded addresses from one container only (C12), checked in M7 |
