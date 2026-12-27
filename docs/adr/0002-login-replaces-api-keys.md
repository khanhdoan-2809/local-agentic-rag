# ADR 0002: Login replaces API keys

Status: accepted, 2026-12-26

## Problem

- An API key named a program, not a person. Everyone who used the chat page shared one key, one rate limit and one list of chats.
- Any key could start an ingest.
- Removing a key meant editing `.env` and restarting the API.

## Decisions

| Decision | Why | Not chosen |
|---|---|---|
| `/api/v1` now takes `Authorization: Bearer <token>` in place of `X-API-Key`, without a new prefix | All clients are ours and change together. **A one-time exception** to ADR 0001 | `/api/v2` with the same routes: twice the code, for no client |
| Every request checks the user and the login in PostgreSQL | Logout, a disabled account or a new role counts from the next request | Trusting the token alone: it would stay good for up to 15 minutes |
| The user's ID takes the place of the key's name | Chats, jobs and rate limits work as before, now for each user | |
| No setting turns login off. Without `DATABASE_URL`, protected routes answer 503 | A forgotten setting must not open the API | Empty means open, as with `API_KEYS` |
| Only admins can ingest | It changes the answers everyone gets | |

## Consequences

- The next breaking change goes in `/api/v2`, as ADR 0001 says.
- `invalid_api_key` stays in `ErrorCode`, unused.
- PostgreSQL down means no chat (503). `/ready` is 503 too.
- Chats and jobs saved under a key's name are not moved. Redis deletes the chats after `SESSION_TTL_SECONDS` without use.
