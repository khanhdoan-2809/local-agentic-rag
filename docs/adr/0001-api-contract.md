# ADR 0001: API contract

Status: accepted, 2026-12-24 (Module 8)

## Problem

- Errors were free text. Three different 503s (server busy, queue full, queue down) could only be told apart by reading an English sentence.
- Paths had no version. Module 7 changed `POST /api/ingest` from 200 to 202, a breaking change, with no way for a client to stay on the old behaviour.
- Responses had no schema, so the OpenAPI page said nothing about them. Its version (0.1.0) no longer matched the app (0.2.0).

## Decisions

| Decision | Why | Not chosen |
|---|---|---|
| Version in the path: `/api/v1` | Visible in logs, metrics and `curl` | A version header: easy to forget, hard to see |
| Errors in RFC 9457 format, plus a stable `code` | A standard, with something a program can branch on | Our own format |
| Old `/api/...` paths stay, unchanged and marked deprecated (until 2027-01-01, see below) | Existing clients keep working while they move | Removing them now, or redirecting (their errors would change shape) |
| `docs/openapi.json` is committed and tested | A contract change shows up in the pull request diff | A tool that detects breaking changes (oasdiff): add it when there are outside clients |
| The contract has its own version, separate from the app's | Most releases don't change the API | One number for both |
| `/health`, `/ready`, `/metrics` have no version | Docker and Prometheus call fixed paths | |

## Consequences

- An `ErrorCode` can be added, but never renamed or removed within v1.
- The snapshot test shows *that* the contract changed. A person still decides whether the change is breaking.
- The old paths were removed on 2027-01-01 and now answer 404, in the error format of v1. There was no `Sunset` period: no client in this repo used them, and the local metrics showed five calls, none since 2026-12-30.
- When FastAPI is upgraded, the generated file may change without an API change: check the diff and regenerate.
