# Login and access control: reading guide

How to read the authentication and authorization code, one file after another. Tests are left out.
Written 2026-12-30 from the code at `d97eb6d`; line numbers move when the code changes. This is part 8 of the [reading guide](reading-guide.md) in detail, with the routes, the page and the admin project.

## 1. Summary

| Question | Name | Where in the code | When it fails |
|---|---|---|---|
| Who are you? | Authentication | [`log_in`](../src/rag_shared/auth/service.py#L50), then [`current_principal`](../src/rag_assistant/api/dependencies.py#L144) on every request | 401 |
| May you do this? | Authorization | [`require_permission`](../src/rag_assistant/api/dependencies.py#L165), and the owner check in each route | 403, or 404 for somebody else's data |

**The idea to keep in mind: a token says who you are, and the database says whether that still counts.** The access token holds no role. The role and the state of the login are read from PostgreSQL on every request.

There are two APIs and one accounts database:

| | Chat API (`rag_assistant`) | Admin API (`rag_admin`) |
|---|---|---|
| Who may log in | Every active user | Active admins only |
| Token audience (`aud`) | `chat` | `admin` |
| Where the refresh token goes | `HttpOnly` cookie for the chat page, response body for scripts | `HttpOnly` cookie in the browser |
| Database user | `rag_chat` | `rag_admin` |
| Routes behind a login | Chat, conversations, jobs, ingest, failed jobs | **None yet** (milestone M4) |

### The two tokens

| | Access token | Refresh token |
|---|---|---|
| Backend analogy | A signed day pass | The row ID of a session, used once |
| What it is | JWT, signed with HS256 | 256 random bits |
| Lives for | 15 minutes | 7 days without use, 30 days in all |
| Sent | With every request | Only to `/auth/refresh` |
| In the database | Not stored | SHA-256 hash only |
| Used twice | Normal | The whole login ends |

## 2. How it works

### Logging in

```mermaid
flowchart TD
    A["Email and password"] --> B["Find the user<br/>then give the connection back"]
    B --> C["Check the password, Argon2id<br/>about 60 ms, also for an unknown email"]
    C --> D{"Right password, active,<br/>and an admin if this is the portal?"}
    D -->|no| X["401, the same text for every reason"]
    D -->|yes| E["Add a row in auth_sessions<br/>this is the login"]
    E --> F["Add a row in refresh_tokens<br/>hash only"]
    F --> G["Return access token + refresh token"]
```

### One request to a protected route

```mermaid
flowchart TD
    A["Authorization: Bearer token"] --> B{"Signature, issuer,<br/>audience and expiry right?"}
    B -->|no| X["401, without a database query"]
    B -->|yes| C{"PostgreSQL: login not ended,<br/>user active?"}
    C -->|no| X2["401"]
    C -->|database down| Y["503"]
    C -->|yes| P["Principal<br/>user ID, login ID, role"]
    P --> D{"Admin route:<br/>does the role allow it?"}
    D -->|no| Z["403"]
    D -->|yes, or not an admin route| R{"Rate limit<br/>chat, ingest, retry"}
    R -->|over| T["429"]
    R -->|ok| E["Endpoint<br/>reads only this user's data"]
```

### Refreshing

```mermaid
flowchart TD
    A["Refresh token"] --> B["Hash it, find the row, lock the row"]
    B -->|not found| X["401"]
    B --> C{"Used before?"}
    C -->|yes| D["End the whole login<br/>log a warning"]
    D --> X
    C -->|no| E{"Token and login<br/>still valid?"}
    E -->|no| X
    E -->|yes| F["Mark it as used<br/>return a new pair"]
```

### The four layers of authorization

| Layer | Rule | Where |
|---|---|---|
| 1. Which app | A login belongs to `chat` or `admin`. An `admin` login only counts while the user is an admin | [`_MAY_USE_APP`](../src/rag_shared/auth/service.py#L29) and the token's audience |
| 2. Which action | Role → permissions | [`ROLE_PERMISSIONS`](../src/rag_shared/auth/permissions.py#L24) |
| 3. Which rows | Your own chats and jobs only | The user ID in each lookup |
| 4. Which tables | `rag_chat` can't change a role or a password, even if its code has a bug | [Database rights in the README](../README.md#user-accounts-database) |

### Who may call what

Tested by calling every route with no login, as a user and as an admin.

| Route | No login | User | Admin |
|---|---|---|---|
| `/health`, `/ready`, `/metrics`, `/docs`, `/openapi.json` | ✅ | ✅ | ✅ |
| `POST /auth/login`, `POST /auth/refresh` | ✅ | ✅ | ✅ |
| `POST /auth/logout`, `POST /auth/logout-all` | 401 | ✅ | ✅ |
| `POST /chat` | 401 | ✅ own chats | ✅ own chats |
| `GET /conversations` | 401 | ✅ own | ✅ own |
| `GET /conversations/{id}`, `DELETE /conversations/{id}` | 401 | ✅ own, else 404 | ✅ own, else 404 |
| `GET /jobs/{id}` | 401 | ✅ own, else 404 | ✅ own, else 404 |
| `POST /ingest` | 401 | 403 | ✅ |
| `GET /failed-jobs`, `POST /failed-jobs/{id}/retry` | 401 | 403 | ✅ everyone's |

The routes from `/auth` down start with `/api/v1`. The old `/api/...` paths of chat, conversations, jobs and ingest have the same checks. Login and failed jobs exist only under `/api/v1`.

**The documents have no owner:** everyone who can chat searches all of them, and cached answers are shared.

## 3. The 8 steps

| Step | Read | Question it answers | Done |
|---|---|---|---|
| 1 | `rag_shared/db/models.py` | What is stored about a login? | |
| 2 | `rag_shared/auth/passwords.py`, `tokens.py` | How is each secret protected? | |
| 3 | `rag_shared/auth/permissions.py` | What may a role do? | |
| 4 | `rag_shared/auth/service.py` | How does a login start, go on and end? | |
| 5 | `rag_assistant/api/dependencies.py` | How does every route get checked? | |
| 6 | `rag_assistant/api/routes/` | Who may call what, and whose data is it? | |
| 7 | `web/shared/api/login.ts`, `web/chat/src/conversation.ts` | What does a client have to do? | |
| 8 | `rag_admin/` | Why is a login in the browser different? | |

**For each step:** read the files in the order given, guess the result of the experiment, run it, then say the "you got it when" line in your own words. Run the experiments from the project root. None of them needs PostgreSQL, Redis or an LLM.

---

### Step 1. The three tables

Read [db/models.py](../src/rag_shared/db/models.py): [`User`](../src/rag_shared/db/models.py#L23) → [`AuthSession`](../src/rag_shared/db/models.py#L47) → [`RefreshToken`](../src/rag_shared/db/models.py#L63). One user has many logins, and one login has many refresh tokens.

**Notice:**
- `AuthSession` is one login on one device. Ending it is one `UPDATE` of `revoked_at`, and it covers all its tokens.
- Used refresh tokens are kept. Without the old row, nobody could tell that a token was used twice.
- `role` and `app` have a `CHECK` in the database, so a bug can't store a third role.
- `failed_login_count` and `locked_until` exist, but **no code uses them yet**.

**Try it.** Somebody copies the whole database. Which column lets them log in?

```powershell
uv run --no-sync python -c "from rag_shared.db import Base; [print(t.name, [c.name for c in t.columns]) for t in Base.metadata.sorted_tables]"
```

<details><summary>Result</summary>

None directly. `password_hash` is Argon2id and `token_hash` is SHA-256 of 256 random bits. Access tokens are not stored at all. A weak password can still be guessed from its hash, but slowly.
</details>

**You got it when** you can say why logging out changes `auth_sessions` and not `refresh_tokens`.

---

### Step 2. Passwords and tokens

1. [auth/passwords.py](../src/rag_shared/auth/passwords.py): [`verify_password`](../src/rag_shared/auth/passwords.py#L22) and [`DUMMY_HASH`](../src/rag_shared/auth/passwords.py#L19).
2. [auth/tokens.py](../src/rag_shared/auth/tokens.py): [`create`](../src/rag_shared/auth/tokens.py#L34), [`read`](../src/rag_shared/auth/tokens.py#L50), [`hash_refresh_token`](../src/rag_shared/auth/tokens.py#L73).

**Two secrets, two kinds of hash:**

| Secret | Hash | Why |
|---|---|---|
| Password | Argon2id: 64 MiB of memory, about 60 ms | People choose guessable passwords, so each guess must be expensive |
| Refresh token | SHA-256: microseconds | Nobody can guess 256 random bits, so slow adds nothing. No salt, so it can be looked up by index |

**Try it, part 1.** Is an unknown email answered faster than a wrong password?

```powershell
uv run --no-sync python -c "import time; from rag_shared.auth.passwords import hash_password as h, verify_password as v; real = h('secret'); t = time.perf_counter(); v('wrong', real); a = time.perf_counter(); v('wrong', None); print(round((a - t) * 1000), 'ms known,', round((time.perf_counter() - a) * 1000), 'ms unknown')"
```

**Part 2.** Can you read a token without the secret? Is it accepted with another secret?

```powershell
uv run --no-sync python -c "import uuid, jwt; from rag_shared.auth.tokens import AccessTokens as T; t = T('x' * 32, 'chat').create(uuid.uuid4(), uuid.uuid4()); print(jwt.decode(t, options={'verify_signature': False})); print(T('y' * 32, 'chat').read(t))"
```

<details><summary>Results</summary>

1. The same, about 60 ms each. Otherwise the answer time would show which emails have an account.
2. Everyone can read it: a JWT is **signed, not encrypted**. It has two IDs, the issuer, the audience and two times, but no role and no email. With another secret, `read` gives `None`.
</details>

**How it breaks:** whoever has `JWT_SECRET` can sign a token for any login that is still active, if they know its user ID and login ID.

**You got it when** you can say why the password needs a slow hash and the refresh token doesn't.

---

### Step 3. Roles and permissions

Read [auth/permissions.py](../src/rag_shared/auth/permissions.py), all 39 lines.

**Notice:**
- Routes ask for a **permission** (`corpus:manage`), never for a role. A third role would be one new line in `ROLE_PERMISSIONS`, and no route would change.
- `Principal` is "who is making this request": the object that Spring Security and .NET also call the principal.
- Only `corpus:manage` is checked anywhere. `chat:use`, `conversations:own` and `jobs:own` are defined, but every role has them and no route asks.

**Try it.** What can an admin do that a user can't?

```powershell
uv run --no-sync python -c "import uuid; from rag_shared.auth.permissions import Permission as P, Principal, Role; [print(r, [str(p) for p in P if Principal(uuid.uuid4(), uuid.uuid4(), r).can(p)]) for r in Role]"
```

<details><summary>Result</summary>

Only `corpus:manage`.
</details>

**How it breaks:** a new role that should *not* chat. Taking `chat:use` away from it does nothing, because no route checks it.

**You got it when** you can say which lines change for a new "editor" role that may ingest.

---

### Step 4. The login service (the heart)

Read [auth/service.py](../src/rag_shared/auth/service.py) in this order, not from top to bottom:

1. [`_LOGIN_COUNTS`](../src/rag_shared/auth/service.py#L31): the one rule for "is this login still good?".
2. [`log_in`](../src/rag_shared/auth/service.py#L50) → [`_new_pair`](../src/rag_shared/auth/service.py#L80).
3. [`find_principal`](../src/rag_shared/auth/service.py#L163): runs on every request.
4. [`refresh_login`](../src/rag_shared/auth/service.py#L106): the hardest function here.
5. [`_end_sessions`](../src/rag_shared/auth/service.py#L231) and the three ways to log out below it.
6. [`find_principal_cached`](../src/rag_shared/auth/service.py#L195) and [`forget_login`](../src/rag_shared/auth/service.py#L224): an optional Redis copy, off by default.

**Notice:**
- `log_in` closes its first session **before** the slow password check. That is your weak spot from 2026-12-26 (pool exhaustion), done right.
- `with_for_update` locks the token's row. Of two refreshes at once, the second waits, then sees `used_at`. This is `SELECT ... FOR UPDATE`, as for a stock counter.
- After a second use, nobody can tell the owner from the thief, so both are logged out.
- A refresh does **not** end the old access token. It works until its 15 minutes are over, or until the login ends.

**Try it.** Which conditions decide whether a login still counts?

```powershell
uv run --no-sync python -c "from rag_shared.auth import service; print(service._LOGIN_COUNTS)"
```

<details><summary>Result</summary>

Four: not ended, not expired, user active, and "a chat login, or the user is an admin". Requests and refreshes share this rule, so they can't disagree.
</details>

To see the row lock work, start PostgreSQL and run `experiments/refresh_row_lock.py` from your learning folder.

**How it breaks:** with `AUTH_CACHE_TTL_SECONDS` on, a disabled user or a removed admin role still works until the copy expires. Only ending the login deletes the copy.

**You got it when** you can say what happens to you and to a thief when the thief refreshes first.

---

### Step 5. The check in front of every route

1. [api/dependencies.py](../src/rag_assistant/api/dependencies.py): [`current_principal`](../src/rag_assistant/api/dependencies.py#L144) → [`authenticate`](../src/rag_assistant/api/dependencies.py#L47) → [`require_client`](../src/rag_assistant/api/dependencies.py#L53) → [`require_permission`](../src/rag_assistant/api/dependencies.py#L165).
2. [application.py, lines 62-72](../src/rag_assistant/application.py#L62): where the engine, the token signer and the cache are built.
3. [errors.py](../src/rag_shared/api/errors.py): only [`not_logged_in`](../src/rag_shared/api/errors.py#L113) and [`_handle_database_down`](../src/rag_shared/api/errors.py#L265).

**Analogy:** middleware, but each route picks its own. They build on each other:

| A route asks for | It gets |
|---|---|
| `CurrentPrincipal` | Login check |
| `Authenticated` | Login check, returns the user ID |
| `Client` | Login check + rate limit |
| `require_permission(...)` | Login check + role check |

**Notice:**
- FastAPI runs each dependency once per request. A route with `Client` **and** `require_permission` still makes one login query.
- The permission comes before the rate limit: a refused ingest is not counted.
- Without `DATABASE_URL`, protected routes answer 503. A forgotten setting closes the API instead of opening it.

**Try it.** PostgreSQL is down. What does a junk token get, and what does a real one get?

```powershell
uv run --no-sync python -c "import uuid; from types import SimpleNamespace as N; from fastapi.testclient import TestClient; from rag_assistant import api; from rag_shared.auth.tokens import AccessTokens; from rag_shared.db import create_db_engine; T = AccessTokens('x' * 32, 'chat'); app = N(db_engine=create_db_engine('postgresql://x:x@127.0.0.1:1/x'), access_tokens=T, auth_cache=None); api.dependencies.get_application = lambda: app; c = TestClient(api.app); print([c.get('/api/v1/conversations', headers={'Authorization': 'Bearer ' + t}).status_code for t in ('junk', T.create(uuid.uuid4(), uuid.uuid4()))])"
```

<details><summary>Result</summary>

`[401, 503]`, after a logged database error. A junk token never reaches the database. A real one can't be checked, so the API says "try later" and not "you are logged out". This is what the JWT is good for here, although every good token is checked in the database anyway.
</details>

**How it breaks:** a new route without any of these dependencies is open to everyone, and nothing warns you.

**You got it when** you can say why a dead database must give 503 and not 401.

---

### Step 6. The routes

1. [routes/auth.py](../src/rag_assistant/api/routes/auth.py): login, refresh, logout, logout-all. Thin: all the logic is in step 4.
2. Role checks: [ingest.py, line 31](../src/rag_assistant/api/routes/ingest.py#L31) on one route, [failed_jobs.py, line 26](../src/rag_assistant/api/routes/failed_jobs.py#L26) on the whole router.
3. Owner checks: [jobs.py, line 91](../src/rag_assistant/api/routes/jobs.py#L91), [conversations.py, line 84](../src/rag_assistant/api/routes/conversations.py#L84), [chat.py, line 65](../src/rag_assistant/api/routes/chat.py#L65).

**Notice:**
- Somebody else's job is a **404**, not a 403. A 403 would confirm that the job exists.
- Chat history is stored under `user ID:session ID`. A stolen session ID finds nothing for another user.
- The check on the router also covers routes that somebody adds to that file later.

**Try it.** Which routes can answer 403? Guess from the code, then ask the contract:

```powershell
uv run --no-sync python -c "import json; d = json.load(open('docs/openapi.json', encoding='utf-8')); print([p for p, ops in d['paths'].items() for op in ops.values() if '403' in op['responses']])"
```

<details><summary>Result</summary>

`/ingest`, `/failed-jobs` and `/failed-jobs/{job_id}/retry`: the three that need `corpus:manage`.
</details>

**How it breaks:** a new route that loads something by ID and forgets to compare the owner. The login check passes, and any user can read any row. This is number 1 in the OWASP API Security Top 10 ("broken object level authorization").

**You got it when** you can say which check stops user A from reading user B's job, and that it isn't `require_permission`.

---

### Step 7. The client

1. [login.ts](../web/shared/api/login.ts), which the chat page and the portal share: [`logIn`](../web/shared/api/login.ts#L97) → [`fetchLoggedIn`](../web/shared/api/login.ts#L121) → [`refresh`](../web/shared/api/login.ts#L77) → [`logOut`](../web/shared/api/login.ts#L109).
2. [conversation.ts](../web/chat/src/conversation.ts): what happens to a question when the login ends ([`send`](../web/chat/src/conversation.ts#L138), then the last lines).

**Notice:**
- The access token is one variable in the page's memory. The refresh token is in a cookie that the page's scripts can't read.
- On a 401, the page refreshes once and sends the request again. That is safe because the API refused it before doing anything.
- [`alone`](../web/shared/api/login.ts#L49): all tabs share the cookie, so they take turns. Two refreshes at once with the same token would end the login.
- Hiding the failed-jobs list from a normal user is only for comfort. The 403 is the real check.

**Think it through.** You reload the page. Are you still logged in?

<details><summary>Answer</summary>

Yes. The access token is gone with the page's memory, but the cookie is still there. The page starts with a refresh and gets a new access token.
</details>

**How it breaks:** the answer to a refresh gets lost on the network. The API has already marked the old token as used, so the next try looks like theft and ends the login.

**You got it when** you can say why a client must never send the same refresh token twice, not even as a retry.

---

### Step 8. The admin API

1. [config.py](../src/rag_admin/config.py) and [api/dependencies.py](../src/rag_admin/api/dependencies.py): [`admin_tools`](../src/rag_admin/api/dependencies.py#L39), then [`require_portal_origin`](../src/rag_admin/api/dependencies.py#L61).
2. [api/routes/browser_auth.py](../src/rag_admin/api/routes/browser_auth.py): [`login`](../src/rag_admin/api/routes/browser_auth.py#L30), [`refresh`](../src/rag_admin/api/routes/browser_auth.py#L49), [`logout`](../src/rag_admin/api/routes/browser_auth.py#L66). The cookie and the `Origin` check are in [browser_login.py](../src/rag_shared/api/browser_login.py), because the chat page logs in the same way ([its routes](../src/rag_assistant/api/routes/browser_auth.py)).
3. [cli.py](../src/rag_admin/cli.py): deletes old logins. It only saves space.

**Why a cookie needs more protection:** a browser sends cookies by itself, so another website could trigger a request in the admin's name (CSRF). A header with a token is never sent by itself.

| Cookie setting | Stops |
|---|---|
| `HttpOnly` | Scripts in the page from reading the token |
| `Secure` | Sending it without HTTPS |
| `SameSite=Strict` | Other websites from using it |
| `Path=/api/v1/auth/browser` | Sending it to routes that don't need it |

The `Origin` check is a second lock behind `SameSite`.

**Try it.** The same refresh without a cookie, from another website and from the portal:

```powershell
uv run --no-sync python -c "from fastapi.testclient import TestClient; from rag_admin import api; from rag_admin.api.dependencies import AdminTools, admin_tools; from rag_shared.rate_limit import MemoryRateLimiter; api.app.dependency_overrides[admin_tools] = lambda: AdminTools(None, None, 'https://admin.example.com', MemoryRateLimiter(0)); c = TestClient(api.app); print([c.post('/api/v1/auth/browser/refresh', headers={'Origin': o}).status_code for o in ('https://evil.example', 'https://admin.example.com')])"
```

<details><summary>Result</summary>

`[403, 401]`. The other website is refused before the cookie is even looked at. The portal is allowed to ask, but it isn't logged in.
</details>

**How it breaks:** two tabs of the portal refresh at the same moment with the same cookie. That looks like theft and ends the login. So `alone` in step 7 is a lock across tabs.

**You got it when** you can say why `/auth/browser/refresh` checks the `Origin`, and `/auth/refresh` in the chat API doesn't.

## 4. What is missing or weak

Nothing below is fixed. Tested with the real code and a temporary SQLite file, not PostgreSQL. The 2.5 GiB in number 1 is calculated, not measured.

| # | What | Effect | Planned? |
|---|---|---|---|
| 1 | **No limit on login attempts.** After 8 wrong passwords, `failed_login_count` is still 0 and the right one works | Passwords can be guessed without end. Each check also takes 64 MiB: 40 at once (all threads) would need about 2.5 GiB, and the chat server has 4 GB for everything | Yes, M5 |
| 2 | **`rag_chat` can add a portal login.** It may insert into `auth_sessions` and `refresh_tokens`, and nothing limits `app` to `chat` | Somebody with the chat server's database password could add an `admin` login with a refresh token they chose, and the admin API accepts it. Separate `JWT_SECRET`s don't help here | Accepted in the [plan, section 4](plans/admin-portal-implementation-plan.md#two-servers-one-codebase): the portal is only reachable from allowed IP addresses. Row-level security (`app = 'chat'` for `rag_chat`) would close it |
| 3 | **The admin API has no protected route.** Its access token opens nothing, and there is no `current_principal` on that side | None today. M4 must add the check before the first user route | Yes, M4 |
| 4 | With the login cache on, a removed role or a disabled account keeps working until the copy expires | None by default: the cache is off | By design, in the README |
| 5 | `/health`, `/ready`, `/metrics`, `/docs` and `/openapi.json` need no login | Shows traffic numbers and model names to anyone who can reach port 8000 | Done on the server: Caddy passes on only `/api/v1` |

How sure number 2 is: the admin API accepted such a login in the test, and the rights come from the README. The insert was not tried as `rag_chat` on PostgreSQL, because Docker was off.

**In production:** none of this runs there yet. Until M7 there is no accounts database and no HTTPS on the server, so don't push a release tag.

## 5. After the 8 steps

| Read | For |
|---|---|
| [ADR 0002](adr/0002-login-replaces-api-keys.md) | Why login replaced API keys, on one page |
| [auth.md, section 3](plans/auth.md#3-authentication-architecture) | Every decision with its alternatives |
| [Admin portal plan](plans/admin-portal-implementation-plan.md), M4 and M5 | What comes next: the admin API, the audit log and login limits |
