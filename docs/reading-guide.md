# Reading guide

How to read this code in 10 stops, one file after another. Tests are left out.
Written 2026-12-30 from the code at `d97eb6d`; line numbers move when the code changes.

## 1. Summary

A question-answering service over documents (today: two Vietnamese banking laws). It answers only from passages it found, and shows its sources.

For a backend developer, it is a normal service with one unusual dependency:

| Part | Backend analogy | Here |
|---|---|---|
| Ingest | An ETL job that fills a search index | Files → chunks → vectors in ChromaDB |
| Retrieval | A search query, then a slower and better sort | Vectors + BM25 → merge → reranker |
| Agent | An orchestrator that calls an unreliable service and checks the result | LangGraph around an LLM |
| Platform | What every API needs | Login, limits, caches, queue, logs, metrics |

**The idea to keep in mind: the code doesn't trust the model.** The code runs the first search, limits the extra ones, and rejects an answer that cites nothing it was given.

| Package | Is | Lines |
|---|---|---|
| `src/rag_assistant/` | The chat project: API, agent, retrieval, ingest, cache, jobs | about 6,550 |
| `src/rag_shared/` | Login, database, errors, logs, metrics. Used by both projects | about 1,550 |
| `src/rag_admin/` | The admin project. So far only the portal's login | about 330 |
| `ui/app.py` | The Streamlit chat page. Talks to the API over HTTP only | 456 |

`rag_assistant` and `rag_admin` never import each other.

## 2. How it fits together

Two paths meet at the index. Ingest writes it, chat reads it.

```mermaid
flowchart TD
    U["Browser → Streamlit<br/>ui/app.py"] --> A["Chat API<br/>login, rate limit, chat slot"]
    A -->|"question"| G["Agent<br/>LangGraph"]
    A -->|"ingest: 202 + job ID"| Q[("Redis<br/>queue, caches, chat history")]
    Q --> W["Ingest worker<br/>exactly one"]
    W -->|"writes"| C[("ChromaDB<br/>chunks and vectors")]
    G --> R["Hybrid search<br/>vectors + BM25 → rerank"]
    R -->|"reads"| C
    G --> L["LLM<br/>Ollama or Bedrock"]
    A --> P[("PostgreSQL<br/>users and logins")]
```

### One question

```mermaid
flowchart TD
    S["shortcuts<br/>small talk, empty index"] --> K["check_cache<br/>Redis"]
    K --> F["first_search<br/>run by the code"]
    F --> M["ask_llm"]
    M -->|"wants another search"| T["run_tools"]
    T -->|"searches left"| M
    T -->|"none left"| X["force_answer<br/>no tools allowed"]
    M -->|"has an answer"| V["check_citations"]
    X --> V
    V -->|"valid citation"| E["remember<br/>cache + history"]
    V -->|"none"| N["Fixed message<br/>not saved"]
```

The first three steps can also end the question by themselves: a fixed reply, a cached answer, or "not found".

### One search

| Step | Keeps | Good at |
|---|---|---|
| Vector search | 20 | Meaning, other wording |
| BM25 | 20 | Exact words, article numbers |
| Merge by rank (RRF) | up to 30 | Using both without comparing their scores |
| Reranker | 6 | Reading question and passage together. Slower, so it only sees the 30 |

### Who depends on what

| When this is down | Chat | Ingest |
|---|---|---|
| Redis | Works, but without caches, history and rate limits | 503: a job must not be lost |
| PostgreSQL | 503: nobody can be checked | 503 |
| The LLM | 502 or 504. Cached answers and small talk still work | Works |

Same Redis, two rules: what only saves time **fails open**, what must not be lost **fails closed**.

## 3. The 10 stops

| Stop | Read | Question it answers | Done |
|---|---|---|---|
| 1 | `models.py`, `interfaces.py` | What data moves, and what does each part need? | ✅ 2026-12-30 |
| 2 | `config.py`, `application.py` | How is everything built and connected? | ✅ 2026-12-30 |
| 3 | `api/routes/chat.py`, `api/dependencies.py` | What happens before and after the agent? | ✅ 2026-12-30 |
| 4 | `agent/rag_agent.py` | How does a question become an answer? | next |
| 5 | `agent/prompts.py`, `agent/citations.py` | What stops a made-up answer? | |
| 6 | `retrieval/hybrid.py` | How are the passages found? | |
| 7 | `ingestion/` | How does a PDF become chunks? | |
| 8 | `api/routes/ingest.py`, `jobs/` | How does slow work leave the request? | |
| 9 | `retrieval/store.py`, `retrieval/index_sync.py`, `cache/` | How do processes agree on one index? | |
| 10 | `rag_shared/auth/`, `rag_admin/` | Who is calling, and may they? | |

**For each stop:** read the files in the order given, guess the result of the experiment, run it, then say the "you got it when" line in your own words. Run the experiments from the project root. None of them needs Redis, PostgreSQL or an LLM.

---

### Stop 1. The data and the seams

1. [models.py](../src/rag_assistant/models.py): follow one document as it changes type: `RawDocument` → [`Chunk`](../src/rag_assistant/models.py#L15) → [`RetrievedChunk`](../src/rag_assistant/models.py#L32) → [`AgentResult`](../src/rag_assistant/models.py#L52).
2. [interfaces.py](../src/rag_assistant/interfaces.py): six Protocols. Look at [`ChatClient`](../src/rag_assistant/interfaces.py#L22) and [`Retriever`](../src/rag_assistant/interfaces.py#L70).

**Analogy:** DTOs and interfaces. But a class fits a Protocol by its shape, like in Go: nothing to inherit.

**Try it.** Does `HybridRetriever` inherit from `Retriever`?

```powershell
uv run --no-sync python -c "from rag_assistant.interfaces import Retriever; from rag_assistant.retrieval import HybridRetriever; print(Retriever in HybridRetriever.__mro__)"
```

<details><summary>Result</summary>

`False`. It only has the same methods. Pyright checks the fit, not Python.
</details>

**How it breaks:** nothing checks a Protocol at run time. A missing method shows up as an `AttributeError` in a request, unless you ran `pyright`.

**You got it when** you can say why the agent works with Ollama, Bedrock and a fake without an `if`.

---

### Stop 2. Settings and wiring

1. [config.py](../src/rag_assistant/config.py): [`Settings`](../src/rag_assistant/config.py#L109), then [`from_env`](../src/rag_assistant/config.py#L199). Skip the small parsers above it.
2. [application.py](../src/rag_assistant/application.py): read [`__init__`](../src/rag_assistant/application.py#L48) from top to bottom, then [`warm_up`](../src/rag_assistant/application.py#L188).

**Analogy:** a dependency injection container, written by hand. It is the only place that knows the concrete classes.

**Notice:**
- `CachedEmbedder` wraps `LocalEmbedder` ([line 101](../src/rag_assistant/application.py#L101)). Search and ingest don't know there is a cache.
- The models are not loaded here. They load on first use, or in `warm_up`.
- Warm-up uses the embedder **without** the cache. A cache hit would skip loading the model.

**Try it.** When does a bad setting fail: at the start, or on the first question?

```powershell
$env:FINAL_TOP_K = '0'; uv run --no-sync python -c "from rag_assistant.config import Settings; Settings.from_env()"; Remove-Item Env:FINAL_TOP_K
```

<details><summary>Result</summary>

`ValueError: FINAL_TOP_K must be >= 1`, at the start. The new version never serves traffic, but the deploy has already stopped the old container: chat is down until the value in `/opt/rag/.env` is fixed.
</details>

**How it breaks:** a new setting that changes answers, but is not in [`ANSWER_SETTINGS`](../src/rag_assistant/agent/rag_agent.py#L45). Old cached answers stay in use for up to 7 days, with no error.

**You got it when** you can name what is built once per process, and what each request creates.

---

### Stop 3. The HTTP edge

1. [api/routes/chat.py](../src/rag_assistant/api/routes/chat.py): the endpoint, [`chat`](../src/rag_assistant/api/routes/chat.py#L43).
2. [api/dependencies.py](../src/rag_assistant/api/dependencies.py): what ran before it. Read [`current_principal`](../src/rag_assistant/api/dependencies.py#L144), [`require_client`](../src/rag_assistant/api/dependencies.py#L53), [`require_chat_slot`](../src/rag_assistant/api/dependencies.py#L92).
3. Then, quickly: [api/main.py](../src/rag_assistant/api/main.py) (startup, routers), [security/](../src/rag_assistant/security/), [errors.py](../src/rag_shared/api/errors.py), [base.py](../src/rag_shared/api/base.py) (request ID, one log line per request).

**The order:** login (401) → rate limit (429) → chat slot (503) → message check (422) → reload the index if it changed → agent, with a budget of 180 seconds (only the Ollama client checks it) → log and metrics.

**Notice:**
- `chat` is `def`, not `async def`: it blocks for a long time, so it runs in the pool of 40 threads. [Line 152 of main.py](../src/rag_assistant/api/main.py#L152) explains it.
- At most 8 chats run at once. The next one is refused at once and does not wait.
- The session key is `user ID:session ID`. A stolen session ID is useless to another user.
- Logs hold lengths and counts, never the question.

**Try it.** How many different status codes can one chat request return?

```powershell
uv run --no-sync python -c "import json; d = json.load(open('docs/openapi.json', encoding='utf-8')); print(sorted(d['paths']['/api/v1/chat']['post']['responses']))"
```

<details><summary>Result</summary>

Nine: 200, 400, 401, 422, 429, 500, 502, 503, 504. Clients branch on `code`, because one status can have several causes.
</details>

**How it breaks:** without the slot limit, 40 slow chats take every thread, and `/ready` waits behind them. The README's load test measured 1.9 seconds.

**You got it when** you can say why "too many requests" is sometimes 429 and sometimes 503.

---

### Stop 4. The agent

1. [agent/rag_agent.py](../src/rag_assistant/agent/rag_agent.py): start in the middle, at [`_build_graph`](../src/rag_assistant/agent/rag_agent.py#L299). It is the table of contents.
2. [`_State`](../src/rag_assistant/agent/rag_agent.py#L178): keys with a reducer are **added to**, the others are **replaced**.
3. The nodes in the order they run, from [`_shortcuts`](../src/rag_assistant/agent/rag_agent.py#L342) to [`_remember`](../src/rag_assistant/agent/rag_agent.py#L628).
4. [`_cache_keys`](../src/rag_assistant/agent/rag_agent.py#L671): when another chat may reuse an answer.
5. Then: [small_talk.py](../src/rag_assistant/agent/small_talk.py), [redis_memory.py](../src/rag_assistant/agent/redis_memory.py), [llm.py](../src/rag_assistant/agent/llm.py), [bedrock_llm.py](../src/rag_assistant/agent/bedrock_llm.py).

**Analogy:** a state machine. Nodes are handlers, edges are transitions, and the state is a row that each handler updates.

**Notice:**
- The first search is shown to the model as if the model had asked for it ([`_first_messages`](../src/rag_assistant/agent/rag_agent.py#L568)). That is the format it was trained on.
- The chat's last 10 messages are sent again on every LLM call. The model remembers nothing.
- An answer is not cached when the index changed while the model was writing.
- `bedrock_llm.py` is an adapter: OpenAI's message format in, Bedrock's out, and back.

**Try it.** Draw the graph yourself from `_build_graph`, then compare:

```powershell
uv run --no-sync python -c "from types import SimpleNamespace as N; from rag_assistant.agent import AgenticRAG; print(AgenticRAG(N(max_agent_tool_calls=3), None, None, None)._graph.get_graph().draw_mermaid())"
```

<details><summary>Result</summary>

Eight nodes. Paste the text into a Mermaid viewer. The only loop is `ask_llm` ↔ `run_tools`.
</details>

**How it breaks:** long chats get slower, because old answers are sent again. In one test the 5th question of a chat hit the 120-second limit.

**You got it when** you can say what ends the loop when the model never stops asking for searches.

---

### Stop 5. What stops a made-up answer

1. [agent/prompts.py](../src/rag_assistant/agent/prompts.py): [`SYSTEM_PROMPT`](../src/rag_assistant/agent/prompts.py#L11), [`SEARCH_TOOL`](../src/rag_assistant/agent/prompts.py#L44), [`FALLBACK_MESSAGES`](../src/rag_assistant/agent/prompts.py#L90).
2. [agent/citations.py](../src/rag_assistant/agent/citations.py): [`_validate_citations`](../src/rag_assistant/agent/citations.py#L30).

**Analogy:** the prompt is client-side validation, `citations.py` is server-side validation. Only the second one is a guarantee.

This is one of your weak spots from 2026-11-28 (the system prompt as a control). Read rule 4 of the prompt, then look for the code that doesn't rely on it.

**Try it.** Three answers: a real citation, an invented one, and none. How many sources does each keep?

```powershell
uv run --no-sync python -c "from rag_assistant.agent.citations import _validate_citations as v; from rag_assistant.models import RetrievedChunk as R; a, b = 'a'*24, 'b'*24; ev = {a: R(a, 'text', 'law.pdf', 8, 1.0)}; print([len(v(t, ev)[1]) for t in ('18 [[' + a + ']]', '18 [[' + b + ']]', '18')])"
```

<details><summary>Result</summary>

`[1, 0, 0]`. The last two become a fixed message, and the model's text is dropped.
</details>

**How it breaks:** the check proves that a cited passage **was retrieved**, not that it **supports the claim**. "The limit is 20" with a citation to a passage that says 10 gets through. An answer with one good and one invented citation also keeps all its text. Catching both is the job of an answer eval, which is not built yet.

**You got it when** you can say what this check proves and what it doesn't.

---

### Stop 6. Search

1. [retrieval/hybrid.py](../src/rag_assistant/retrieval/hybrid.py): [`search`](../src/rag_assistant/retrieval/hybrid.py#L196) first, then [`reciprocal_rank_fusion`](../src/rag_assistant/retrieval/hybrid.py#L32), then [`_IndexSnapshot`](../src/rag_assistant/retrieval/hybrid.py#L74).
2. The parts it calls: [embeddings.py](../src/rag_assistant/retrieval/embeddings.py), [bm25.py](../src/rag_assistant/retrieval/bm25.py), [reranking.py](../src/rag_assistant/retrieval/reranking.py).

**The merge formula:** each list gives a chunk `1 / (60 + rank)`, and the points are added. Only ranks count, because a cosine distance and a BM25 score have different units.

**Notice:** a search takes one reference to the snapshot and uses only that. A refresh builds a new snapshot and swaps it in with one assignment, so readers need no lock. This is copy-on-write.

**Try it.** Vectors say `a, b, c`. BM25 says `c, a`. Which one is second?

```powershell
uv run --no-sync python -c "from rag_assistant.retrieval import reciprocal_rank_fusion as rrf; print(rrf([['a', 'b', 'c'], ['c', 'a']]))"
```

<details><summary>Result</summary>

`a`, `c`, `b`. `c` beats `b` because both lists found it.
</details>

**How it breaks:** the reranker can push a good passage out. And a passage that isn't among the 30 never reaches it. In the baseline, 29 of 33 questions and 35 of 43 passages are found.

**You got it when** you can say why the reranker doesn't score every chunk.

---

### Stop 7. From PDF to chunks

1. [ingestion/pipeline.py](../src/rag_assistant/ingestion/pipeline.py): [`ingest`](../src/rag_assistant/ingestion/pipeline.py#L57), the whole flow in one function.
2. In the order it calls them: [loaders.py](../src/rag_assistant/ingestion/loaders.py) → [normalize.py](../src/rag_assistant/ingestion/normalize.py) → [articles.py](../src/rag_assistant/ingestion/articles.py) → [chunking.py](../src/rag_assistant/ingestion/chunking.py).

**Analogy:** an ETL job with content hashes, so running it twice changes nothing.

**Notice:**
- A law is split by article (Điều), then between clauses (khoản). Every chunk starts with its article's name, so it makes sense alone.
- The chunk ID is a hash of source, page, position and text. Same IDs → the file is skipped before the slow embedding step ([line 155](../src/rag_assistant/ingestion/pipeline.py#L155)).
- New chunks are written before old ones are deleted.

**Try it.** You rename a file and change nothing in it. Is it embedded again?

```powershell
uv run --no-sync python -c "from rag_assistant.ingestion.chunking import _stable_id as i; print(i('law.pdf', 8, 0, 'x'), i('law.pdf', 8, 0, 'x'), i('new-name.pdf', 8, 0, 'x'))"
```

<details><summary>Result</summary>

The third ID is different, so the file is indexed again. The vectors still come from the embedding cache if it has them: that key is the model and the text, not the file name.
</details>

**How it breaks:** one corrupt file stops the whole folder. See [section 4](#4-found-while-reading).

**You got it when** you can say what each of these costs: an unchanged file, a renamed file, a new `CHUNK_WORDS`.

---

### Stop 8. The job queue

1. [api/routes/ingest.py](../src/rag_assistant/api/routes/ingest.py): checks, stores a job, answers 202.
2. [jobs/queue.py](../src/rag_assistant/jobs/queue.py): [`Job`](../src/rag_assistant/jobs/queue.py#L47), then in [`RedisJobQueue`](../src/rag_assistant/jobs/queue.py#L192): `submit` → `claim` → `finish` → `requeue_abandoned`.
3. [jobs/worker.py](../src/rag_assistant/jobs/worker.py): [`run_once`](../src/rag_assistant/jobs/worker.py#L74), then [`run`](../src/rag_assistant/jobs/worker.py#L167).
4. Then: [routes/jobs.py](../src/rag_assistant/api/routes/jobs.py), [routes/failed_jobs.py](../src/rag_assistant/api/routes/failed_jobs.py), [jobs/sampler.py](../src/rag_assistant/jobs/sampler.py), [worker.py](../src/rag_assistant/worker.py).

**Analogy:** SQS with its in-flight messages and a dead-letter queue, built from a few Redis keys.

**Notice:**
- `claim` moves the ID with one atomic `LMOVE`. A worker that dies leaves its job in the claimed list, and the next start puts it back.
- So a job runs **at least** once. That is only safe because ingest is idempotent (stop 7).
- Exactly one worker, because embedded Chroma allows one writing process.

**Try it.** A worker takes a job and dies. The next one takes it again. What does the job say?

```powershell
uv run --no-sync python -c "from rag_assistant.jobs import Job; j = Job.new('me', '.'); j.start(); j.start(); print(j.status, j.attempts)"
```

<details><summary>Result</summary>

`running 2`. After 3 attempts the worker gives up and puts the job on the dead-letter list.
</details>

**How it breaks:** a job that hangs blocks the only worker. An alert shows it after 30 minutes, but nothing stops it. The heartbeat can't show it: it has its own thread.

**You got it when** you can say why a crash is retried but an exception isn't.

---

### Stop 9. One index, many processes

1. [retrieval/store.py](../src/rag_assistant/retrieval/store.py): [`_validate_collection_metadata`](../src/rag_assistant/retrieval/store.py#L52), [`replace_source`](../src/rag_assistant/retrieval/store.py#L105), [`reopen`](../src/rag_assistant/retrieval/store.py#L177).
2. [retrieval/index_sync.py](../src/rag_assistant/retrieval/index_sync.py): [`publish`](../src/rag_assistant/retrieval/index_sync.py#L68) and [`ensure_fresh`](../src/rag_assistant/retrieval/index_sync.py#L83).
3. [cache/](../src/rag_assistant/cache/): [backends.py](../src/rag_assistant/cache/backends.py), [embedder.py](../src/rag_assistant/cache/embedder.py), [fail_fast.py](../src/rag_assistant/cache/fail_fast.py), [versions.py](../src/rag_assistant/cache/versions.py).

**Analogy:** the index version is an ETag. The worker publishes a new one, and each API process compares before a chat and reloads only when it differs. `FailFastPool` is a circuit breaker.

The same version is part of every answer's cache key. So an ingest deletes nothing in the cache: old keys are just never read again.

Your weak spot "same dimensions doesn't mean compatible" is here in code: `_validate_collection_metadata` refuses an index that was built with another embedding model.

**Try it.** Same text, another embedding model. Same cache key?

```powershell
uv run --no-sync python -c "from rag_assistant.cache import make_key; print(make_key('bge-m3', 'hello')[:8], make_key('other-model', 'hello')[:8])"
```

<details><summary>Result</summary>

Two different keys, so vectors of two models never mix.
</details>

**How it breaks:** new weights under the same model name. The name and dimension still match, so nothing notices, and search quietly gets worse. The model revision is not pinned today.

**You got it when** you can follow one ingest from "published" to the first chat that sees it.

---

### Stop 10. Login and the admin project

In detail, in 8 steps: [auth-reading-guide.md](auth-reading-guide.md).

1. [db/models.py](../src/rag_shared/db/models.py): three tables: users, logins, refresh tokens.
2. [auth/tokens.py](../src/rag_shared/auth/tokens.py) → [auth/passwords.py](../src/rag_shared/auth/passwords.py) → [auth/permissions.py](../src/rag_shared/auth/permissions.py).
3. [auth/service.py](../src/rag_shared/auth/service.py): [`log_in`](../src/rag_shared/auth/service.py#L50) → [`find_principal`](../src/rag_shared/auth/service.py#L163) → [`refresh_login`](../src/rag_shared/auth/service.py#L106).
4. [rag_admin/api/](../src/rag_admin/api/): [`require_portal_origin`](../src/rag_admin/api/dependencies.py#L46) and [browser_auth.py](../src/rag_admin/api/routes/browser_auth.py).
5. The client side: [`call_api`](../ui/app.py#L44) in `ui/app.py`.

**Notice:**
- The access token is a JWT, but every request still checks the database. So a logout counts at once.
- A refresh token works once. A second use means two people have it, so the whole login ends.
- `log_in` closes its first database session **before** the slow password check, and opens a second one after. That is your weak spot from 2026-12-26 (pool exhaustion), done right.
- Chat clients get the refresh token in the response body. The portal gets it in an `HttpOnly` cookie, so it also needs the `Origin` check.

**Try it.** Both APIs use the same secret by mistake. Does the admin API accept a chat token?

```powershell
uv run --no-sync python -c "import uuid; from rag_shared.auth.tokens import AccessTokens as T; s = 'x'*32; t = T(s, 'chat').create(uuid.uuid4(), uuid.uuid4()); print(T(s, 'chat').read(t) is not None, T(s, 'admin').read(t))"
```

<details><summary>Result</summary>

`True None`. The audience in the token doesn't match, so it is refused.
</details>

**How it breaks:** two refreshes at once with the same token look like theft and end the login. Two browser tabs can do that.

**You got it when** you can say why a JWT alone is not enough for a logout that counts at once.

## 4. Found while reading

Nothing below is fixed yet.

| # | What | Effect | How sure |
|---|---|---|---|
| 1 | **One corrupt file stops a folder ingest halfway.** [`ingest`](../src/rag_assistant/ingestion/pipeline.py#L119) raises at that file, so `refresh()` and `publish()` at the end never run | Files before it are on disk but not searchable until a later ingest works or the API restarts. Files after it are never read. The UI button always ingests the whole folder, so a retry stops at the same file | Tested with the real pipeline and Chroma, and fake models, in a temporary folder |
| 2 | [`.env.example`](../.env.example#L6) sets `LLM_PROVIDER=bedrock`, but the README's Quick start is for Ollama | Someone who follows the Quick start needs AWS credentials to chat | Read in both files |
| 3 | The README's server setup downloads `sample_loan_policy.md`, which is no longer in the repo. "Good to know" still mentions the sample files | The command would fail with a 404 | The file is not in the local `master`; the link was not opened |
| 4 | `deploy/compose.prod.yml` still passes `UI_API_KEY` | None: `ui/app.py` doesn't read it | Read in both files |
| 5 | [`loaders.py`](../src/rag_assistant/ingestion/loaders.py#L60) imports `fitz` | A deprecation warning. A future PyMuPDF will remove that name | Seen when running it |
| 6 | **A wrong `EMBEDDING_DIMENSION` locks a new collection.** [`ChromaStore`](../src/rag_assistant/retrieval/store.py#L11) writes the dimension into the collection before the model is loaded and checked | With the value corrected, the app still refuses to start, although the collection is empty. A new `CHROMA_COLLECTION` name gets around it | Tested with the real model in a temporary folder |
| 7 | [`redis_url`](../src/rag_assistant/config.py#L153) and `ollama_api_key` are shown when `Settings` is printed; `database_url` and `jwt_secret` are hidden | None today: no code prints `Settings`. A debug line could put a Redis password into the logs | Tested with made-up values |
| 8 | **A fault inside the server can look like the user's mistake.** [`chat`](../src/rag_assistant/api/routes/chat.py#L94) turns every `ValueError` into a 400, but the embedder raises `ValueError` too | The user gets `chat_rejected` with the internal text, and the log has a warning without a stack trace. The same fault as another exception type is a 502 with an error in the log | Tested on the real API, with a fake embedder that fails |
| 9 | [`require_chat_slot`](../src/rag_assistant/api/dependencies.py#L92) says its 503 needs no thread, but the login check and the rate limit before it do | None with 8 slots. With 40 slots taken, the next chat waited 2 seconds for a thread instead of being refused | Tested with a stub LLM |

The test for number 1, with files `a.md`, `b.pdf` (corrupt) and `c.md`:

| Moment | On disk | Searchable chunks |
|---|---|---|
| After the failed ingest | `a.md` | 0 |
| After a retry | `a.md` | 0 |
| After removing `b.pdf` and ingesting again | `a.md`, `c.md` | 2 |

## 5. After the tour

| Read | For |
|---|---|
| [evaluation.py](../src/rag_assistant/evaluation.py), [tools/evaluate.py](../tools/evaluate.py), [rag-evaluation.md](plans/rag-evaluation.md) | Measuring search: Hit@6 is 88%, Recall@6 is 81%, MRR is 0.72 |
| [observability/](../src/rag_shared/observability/) | Request IDs, JSON logs, step timings, metrics |
| [docker-compose.yml](../docker-compose.yml), [deploy/compose.prod.yml](../deploy/compose.prod.yml) | The worker is its own container locally, and a thread in the API in production |
| [release.yml](../.github/workflows/release.yml), [infra/](../infra/) | Tag → images → deploy through SSM, without SSH or stored AWS keys |
| [ADR 0001](adr/0001-api-contract.md), [ADR 0002](adr/0002-login-replaces-api-keys.md) | Why the API and the login are built this way |

Not built yet: an answer eval, a limit on how long a job may run, private documents per user, and the admin portal itself.
