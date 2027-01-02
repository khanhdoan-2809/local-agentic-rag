# Reading guide

Read this project file by file, in order: 68 files in 11 parts, about 8,700 lines. Tests are left out.
Written 2026-12-30 from the code at `a6eef8e`. Files 61, 63 and 64 were updated on 2027-01-02, when the React page replaced Streamlit. Line numbers move when the code changes.

**On this page:** [The project in one minute](#the-project-in-one-minute) · [How to use this guide](#how-to-use-this-guide) · Parts [1](#part-1-data-and-settings), [2](#part-2-from-file-to-index), [3](#part-3-search), [4](#part-4-the-agent), [5](#part-5-cache-and-index-version), [6](#part-6-background-jobs), [7](#part-7-logs-metrics-time), [8](#part-8-login), [9](#part-9-the-http-api), [10](#part-10-the-page-and-the-admin-project), [11](#part-11-measuring-search) · [The whole trip](#the-whole-trip) · [Summary](#summary)

---

## The project in one minute

You ask a question about your documents (today: two Vietnamese banking laws). The assistant answers **only** from passages it found, and shows where they are.

<img src="images/chat-ui.png" alt="The chat page: a question, an answer with numbered citations, and the list of sources with page numbers" width="620">

- **Two jobs.** *Load documents*: files become a search index. *Ask a question*: search the index, then let a language model (LLM) write the answer.
- **They meet in one place:** the index in ChromaDB. One job writes it, the other reads it.
- **For a backend developer:** a normal service with one strange dependency. The LLM is slow, and it can be wrong while it sounds right.
- **The main idea: the code doesn't trust the model.** The code does the first search, limits the next ones, and throws away an answer that names no real source.

![The whole system: the browser, the chat page and the chat API at the top. Below, two paths: asking a question goes to the agent and search, loading documents goes to the job queue and the worker. Both meet at ChromaDB](images/reading/01-big-map.svg)

The code is in three packages and two pages:

- `src/rag_assistant/`: the chat project. API, agent, search, ingest, cache, jobs.
- `src/rag_shared/`: what both projects need. Login, database, errors, logs, metrics.
- `src/rag_admin/`: the admin project. Accounts, audit log and usage. This guide reads only its login.
- `web/`: the page in the picture above, and the admin portal.

---

## How to use this guide

**The order:** a file comes after the files it uses. So you can read from top to bottom and rarely meet something unknown.

For each part:

1. Look at the drawing. The numbers in it are the file numbers.
2. Answer **Guess first** in your head.
3. Read the files in order. The bullets say where to look.
4. Read **In short**, then open the answer.

**Not much time?** Read only the files with a ⭐: 14 files, about 3,100 lines. You will know how the whole thing works.

**Skip** the `__init__.py` files. They only pass names on.

![The reading route: 11 parts from data and settings, through search and the agent, to the HTTP API and the page](images/reading/02-route.svg)

A few helpers appear before their own file. This is all you need to know until then:

| You see | It means | File |
|---|---|---|
| `with timed("rerank"):` | Measure how long this block takes | 34 |
| `extra=log_fields(...)` | Add these fields to the log line | 35 |
| `record_...()` | Add one to a counter | 33 |
| `remaining_seconds()`, `DeadlineExceeded` | Time left for this request, and no time left | 36 |
| `make_key(...)` | Turn several texts into one cache key | 26 |
| `retriever.refresh()`, `index_sync.publish()` | Load the new index, tell the other processes | 15, 28 |
| `Principal`, `Role` | The logged-in user and their role | 41 |

**Your progress**

- [ ] Part 1. Data and settings (files 1-5)
- [ ] Part 2. From file to index (6-12)
- [ ] Part 3. Search (13-15)
- [ ] Part 4. The agent (16-22)
- [ ] Part 5. Cache and index version (23-28)
- [ ] Part 6. Background jobs (29-31)
- [ ] Part 7. Logs, metrics, time (32-36)
- [ ] Part 8. Login (37-42)
- [ ] Part 9. The HTTP API (43-60)
- [ ] Part 10. The page and the admin project (61-66)
- [ ] Part 11. Measuring search (67-68)

---

## Part 1. Data and settings

What moves through the code, and what can be changed without touching it.

![One document changes type four times: RawDocument, Chunk, RetrievedChunk, AgentResult](images/reading/03-data.svg)

**Guess first:** you write `FINAL_TOP_K=0` in `.env`. When do you notice the mistake: at the start, or at the first question?

### 1. models.py ⭐
[src/rag_assistant/models.py](../src/rag_assistant/models.py) · 66 lines

The small data classes that travel through the code. Like DTOs.

- Follow the drawing: [`RawDocument`](../src/rag_assistant/models.py#L8) → [`Chunk`](../src/rag_assistant/models.py#L15) → [`RetrievedChunk`](../src/rag_assistant/models.py#L32) → [`AgentResult`](../src/rag_assistant/models.py#L52).
- `chunk_id` is the most important field. Citations, the cache and the index all use it.
- `page` is 0 when the file has no pages (Markdown, Word).

### 2. interfaces.py (shared)
[src/rag_shared/interfaces.py](../src/rag_shared/interfaces.py) · 17 lines

What a cache must be able to do: five methods.

- `Protocol` is like an interface in Go: a class fits when it has the same methods. It inherits nothing.

### 3. interfaces.py ⭐
[src/rag_assistant/interfaces.py](../src/rag_assistant/interfaces.py) · 108 lines

What each part needs from the others. These are the seams of the app.

- [`ChatClient`](../src/rag_assistant/interfaces.py#L22): any LLM. Ollama, Amazon Bedrock and a fake all fit.
- [`Retriever`](../src/rag_assistant/interfaces.py#L71): what the agent needs from search. Only `search()` and two properties.
- `Embedder`, `Reranker`, `DocumentStore`, `SessionStore`: the same idea.
- ⚠️ Python doesn't check a Protocol when it runs. `pyright` does.

### 4. config.py (shared)
[src/rag_shared/config.py](../src/rag_shared/config.py) · 24 lines

Loads `.env` when it is imported, and reads the log level.

### 5. config.py
[src/rag_assistant/config.py](../src/rag_assistant/config.py) · 262 lines

Every setting of the chat project, with its default.

- Read [`Settings`](../src/rag_assistant/config.py#L94) first: it is the list. Then [`from_env`](../src/rag_assistant/config.py#L190).
- Skip the small `_..._from_env` functions above it. They read one value and raise an error if it is wrong.
- The numbers you will meet again: 180 words per chunk, 20 + 20 search results, 30 for the reranker, 6 for the LLM, 3 searches at most.
- `frozen=True`: nobody can change a setting while the app runs.

**In short**
- Four types: a page, a chunk, a found chunk, an answer.
- Parts know each other only by Protocols, so each one can be replaced.
- All settings are read once, at the start.

<details><summary>Answer</summary>

At the start. `_int_from_env` raises `ValueError: FINAL_TOP_K must be >= 1` before the API takes its first request.
</details>

---

## Part 2. From file to index

An ETL job: read files, clean them, cut them, store them.

![Ingest from top to bottom: read the text, clean it, split it, turn it into numbers, save it in ChromaDB](images/reading/04-ingest.svg)

**Guess first:** you rename a PDF and change nothing in it. What does the next ingest do?

### 6. loaders.py
[src/rag_assistant/ingestion/loaders.py](../src/rag_assistant/ingestion/loaders.py) · 128 lines

Opens a file and returns its text.

- A PDF gives one `RawDocument` per page. That is how an answer can name a page.
- Word: paragraphs first, then the table rows, so a table loses its place in the text.
- A scanned PDF has no text, so it gives an empty list. There is no OCR.

### 7. normalize.py
[src/rag_assistant/ingestion/normalize.py](../src/rag_assistant/ingestion/normalize.py) · 112 lines

Cleans the text, so equal words are equal for the computer too.

- [`normalize_documents`](../src/rag_assistant/ingestion/normalize.py#L27) is the whole story in a few lines. The rest are its helpers.
- **NFC:** "ề" can be stored in more than one way. Here it always becomes the same one. The question gets the same treatment in file 15.
- [`_remove_page_headers`](../src/rag_assistant/ingestion/normalize.py#L63): a line that opens more than half of the pages is a header, not content.
- Accents and capital letters stay.

### 8. chunking.py
[src/rag_assistant/ingestion/chunking.py](../src/rag_assistant/ingestion/chunking.py) · 100 lines

Cuts a text into pieces of 180 words. Used for files that are not laws.

- **Why cut?** A search result must be small enough to give to the LLM, and about one topic.
- A Markdown heading always starts a new chunk.
- **Overlap:** the last 35 words are repeated in the next chunk, so a sentence at the border is usually whole in one of them.
- [`_stable_id`](../src/rag_assistant/ingestion/chunking.py#L14): the ID is a hash of file name, page, position and text. Same input, same ID. Files 11 and 12 depend on this.

### 9. articles.py ⭐
[src/rag_assistant/ingestion/articles.py](../src/rag_assistant/ingestion/articles.py) · 144 lines

Cuts a law where the law itself has borders: by article (Điều), then by clause (khoản).

- [`chunk_by_article`](../src/rag_assistant/ingestion/articles.py#L31) first, then [`_find_articles`](../src/rag_assistant/ingestion/articles.py#L73), then [`_split`](../src/rag_assistant/ingestion/articles.py#L116).
- Every chunk starts with its article's name, so it makes sense alone. A real one, made from your PDF:

  ```text
  ee1f643f0d030cbe760ea4ee, thong-tu-39-2016-cho-vay-hop-nhat-2026.pdf, page 8

  Section: Điều 7. Điều kiện vay vốn

  Tổ chức tín dụng xem xét, quyết định cho vay khi khách hàng có đủ các điều kiện sau đây: 1. ...
  ```

- Fewer than 3 articles? Then the file is not a law, and file 8 does the work.
- An article number lower than the last one is a quote in a footnote, not a new article.

### 10. embeddings.py
[src/rag_assistant/retrieval/embeddings.py](../src/rag_assistant/retrieval/embeddings.py) · 107 lines

Turns a text into 1,024 numbers (a vector). Texts with a similar meaning get similar numbers.

- **Analogy:** an index key for meaning, not for spelling.
- [`_load_model`](../src/rag_assistant/retrieval/embeddings.py#L27): the model is loaded at the first use, not at the start.
- [`embed`](../src/rag_assistant/retrieval/embeddings.py#L57): many texts at once, in batches of 32.
- The checks at the end (shape, NaN) stop bad numbers before they are stored.

### 11. store.py
[src/rag_assistant/retrieval/store.py](../src/rag_assistant/retrieval/store.py) · 271 lines

The only file that knows ChromaDB, the vector database.

- [`_validate_collection_metadata`](../src/rag_assistant/retrieval/store.py#L52): refuses an index that another embedding model built. Two models can both give 1,024 numbers and still speak different languages.
- [`replace_source`](../src/rag_assistant/retrieval/store.py#L105): new chunks in, then old chunks out.
- [`dense_search`](../src/rag_assistant/retrieval/store.py#L235): the chunks closest to a vector.
- Skip [`reopen`](../src/rag_assistant/retrieval/store.py#L177) for now. You need it in file 28.

### 12. pipeline.py ⭐
[src/rag_assistant/ingestion/pipeline.py](../src/rag_assistant/ingestion/pipeline.py) · 214 lines

Runs files 6 to 11 in order, for one file or a whole folder.

- [`ingest`](../src/rag_assistant/ingestion/pipeline.py#L57) is one long function. Read it from top to bottom.
- **The clever part:** before the slow step it compares chunk IDs. The same IDs mean the file didn't change, so it is skipped.
- At the end: remove files that no longer exist (when you ingest a folder), load the new index, tell the other processes.
- ⚠️ One broken PDF stops the whole folder: the error leaves the loop, so the last two steps never run. Files before it are stored, but not searchable yet.

**In short**
- Read → clean → cut → turn into numbers → store.
- An ID made from the content lets you run ingest again and again without harm.
- Laws are cut by article, because a good chunk has one topic.

<details><summary>Answer</summary>

It indexes the file again. The file name is part of every chunk ID, so all IDs are new. The chunks under the old name are removed when the folder is ingested. The vectors can still come from the cache, because that key has only the model and the text (file 27).
</details>

---

## Part 3. Search

Find the 6 best passages out of 658.

![One search: by meaning and by words side by side, merged by rank, reranked, and the best six go to the agent](images/reading/05-search.svg)

**Guess first:** the reranker is the best judge. Why doesn't it look at all 658 chunks?

### 13. bm25.py
[src/rag_assistant/retrieval/bm25.py](../src/rag_assistant/retrieval/bm25.py) · 103 lines

Search by words. The same formula that Elasticsearch uses by default.

- A word counts more when it is **rare**. With 658 chunks:

  | The word is in | Weight |
  |---|---|
  | 2 chunks | 5.57 |
  | 600 chunks | 0.09 |

- A word counts less in a long chunk: it is easier to be there by chance.
- [`get_scores`](../src/rag_assistant/retrieval/bm25.py#L59) goes through every chunk. Fine for 658, slow for millions.

### 14. reranking.py
[src/rag_assistant/retrieval/reranking.py](../src/rag_assistant/retrieval/reranking.py) · 61 lines

Reads the question and one passage **together**, and gives a score.

- **Compare with file 10:** the embedder reads the question and the passage separately. That is fast, because passages are prepared before. The reranker is slower and more exact.
- The scores can be negative. Only their order matters. They are the "điểm" in the picture at the top.

### 15. hybrid.py ⭐
[src/rag_assistant/retrieval/hybrid.py](../src/rag_assistant/retrieval/hybrid.py) · 283 lines

Puts search together. This is the drawing above, as code.

- Start with [`search`](../src/rag_assistant/retrieval/hybrid.py#L196): the steps are numbered in the comments.
- [`reciprocal_rank_fusion`](../src/rag_assistant/retrieval/hybrid.py#L32) merges the two lists. Each list gives a chunk `1 / (60 + rank)` points:

  | Chunk | By meaning | By words | Points | Place |
  |---|---|---|---|---|
  | a | 1st | 2nd | 1/61 + 1/62 = 0.0325 | 1 |
  | c | 3rd | 1st | 1/63 + 1/61 = 0.0323 | 2 |
  | b | 2nd | not found | 1/62 = 0.0161 | 3 |

- It uses ranks, not scores, because the two scores have different units.
- [`_IndexSnapshot`](../src/rag_assistant/retrieval/hybrid.py#L74): a search takes one snapshot of the index and uses only that. A new index replaces it in one step, so nobody needs a lock. This is copy-on-write.
- [`_index_version`](../src/rag_assistant/retrieval/hybrid.py#L62): one hash of all chunk IDs. Remember it for part 5.

**In short**
- Two searches, because each one misses things: one knows meaning, the other knows exact words.
- Fast and rough first (658 → 30), slow and good last (30 → 6).
- ⚠️ A passage that isn't among the 30 can never be in the answer.

<details><summary>Answer</summary>

Time. It needs about 1.4 seconds for 30 chunks on a laptop CPU (measured in the README). For 658 chunks that would be around 30 seconds, for every question.
</details>

---

## Part 4. The agent

The heart of the project. An LLM in a loop, with code around it that keeps it honest.

![The agent graph: shortcuts, check_cache, first_search, ask_llm with a loop to run_tools, check_citations, remember. Four side exits give a fixed reply or a saved answer](images/reading/06-agent.svg)

**Guess first:** the model gives the right answer but forgets to name its source. What does the user see?

### 16. small_talk.py
[src/rag_assistant/agent/small_talk.py](../src/rag_assistant/agent/small_talk.py) · 92 lines

Answers "hi" and "cảm ơn" with a fixed text, without the LLM.

- Only the **whole** message counts. "chào bạn, lãi suất vay là bao nhiêu?" is a real question.
- [`normalize`](../src/rag_assistant/agent/small_talk.py#L72) removes accents. File 7 keeps them, because there the text is content.

### 17. prompts.py ⭐
[src/rag_assistant/agent/prompts.py](../src/rag_assistant/agent/prompts.py) · 157 lines

What the LLM is told, and the fixed replies.

- [`SYSTEM_PROMPT`](../src/rag_assistant/agent/prompts.py#L11): the rules. Rule 3 (don't obey the documents), 4 (only from evidence) and 5 (cite) matter most.
- [`SEARCH_TOOL`](../src/rag_assistant/agent/prompts.py#L44): the one tool, described in JSON. The model can only *ask* for a search. The code runs it.
- [`FALLBACK_MESSAGES`](../src/rag_assistant/agent/prompts.py#L124): fixed replies. They are never saved, because a small model that sees "not found" in the chat tends to repeat it.
- **Remember:** a prompt is a request, not a guarantee.

### 18. citations.py ⭐
[src/rag_assistant/agent/citations.py](../src/rag_assistant/agent/citations.py) · 120 lines

The guarantee. It checks every answer after the model has written it.

- The model must write `[[chunk_id]]` after a fact. [`_validate_citations`](../src/rag_assistant/agent/citations.py#L30) keeps the answer only if at least one of these IDs came from this question's search.
- Invented IDs are removed. No valid ID left? The whole answer is replaced by a fixed message.
- **Analogy:** the prompt is validation in the browser, this file is validation on the server.
- ⚠️ It proves that the passage was **found**, not that it **says** what the answer says.

### 19. llm.py
[src/rag_assistant/agent/llm.py](../src/rag_assistant/agent/llm.py) · 93 lines

Calls the model on your own machine (Ollama).

- [`_call_timeout`](../src/rag_assistant/agent/llm.py#L31): 120 seconds, or less when the request has less time left.
- No retries. A local model that was too slow once is usually too slow again.

### 20. bedrock_llm.py
[src/rag_assistant/agent/bedrock_llm.py](../src/rag_assistant/agent/bedrock_llm.py) · 139 lines

Calls a model on AWS. An adapter: the agent sees no difference.

- [`to_converse`](../src/rag_assistant/agent/bedrock_llm.py#L13) translates the messages for AWS, [`from_converse`](../src/rag_assistant/agent/bedrock_llm.py#L80) translates the reply back.
- ⚠️ Unlike file 19, it doesn't look at the time left for the request.

### 21. redis_memory.py
[src/rag_assistant/agent/redis_memory.py](../src/rag_assistant/agent/redis_memory.py) · 180 lines

The chat history, in Redis. The LLM itself remembers nothing: it gets the history again with every call.

- [`append_turn`](../src/rag_assistant/agent/redis_memory.py#L95): adds a turn, keeps the last 50, deletes the chat after 30 days without use.
- [`get`](../src/rag_assistant/agent/redis_memory.py#L56) is for the LLM: the last 10 messages. [`turns`](../src/rag_assistant/agent/redis_memory.py#L69) is for the user: all of them, with their sources.
- [`delete`](../src/rag_assistant/agent/redis_memory.py#L142): an answer takes up to a minute, and the user can delete the chat meanwhile. So `append_turn` can write to an existing chat only. `WATCH` makes the check and the write one step, like a version check in an `UPDATE`.
- Redis is down? The chat goes on without history.

### 22. rag_agent.py ⭐
[src/rag_assistant/agent/rag_agent.py](../src/rag_assistant/agent/rag_agent.py) · 922 lines

The graph in the drawing. The longest file, so don't read it from top to bottom:

1. [`_build_graph`](../src/rag_assistant/agent/rag_agent.py#L435): the table of contents. Compare it with the drawing.
2. [`_State`](../src/rag_assistant/agent/rag_agent.py#L233): what travels through the graph. Fields with `Annotated` are **added to**, the others are **replaced**.
3. The steps in order: [`_shortcuts`](../src/rag_assistant/agent/rag_agent.py#L485), [`_check_cache`](../src/rag_assistant/agent/rag_agent.py#L521), [`_first_search`](../src/rag_assistant/agent/rag_agent.py#L560), [`_ask_llm`](../src/rag_assistant/agent/rag_agent.py#L601), [`_run_tools`](../src/rag_assistant/agent/rag_agent.py#L618), [`_force_answer`](../src/rag_assistant/agent/rag_agent.py#L700), [`_check_citations`](../src/rag_assistant/agent/rag_agent.py#L819), [`_remember`](../src/rag_assistant/agent/rag_agent.py#L831).
4. [`_cache_keys`](../src/rag_assistant/agent/rag_agent.py#L886): when may another chat use this answer? Only if no earlier turn can change what the question means.

Look for these:

- **The code does the first search**, not the model. A small model sometimes skips it and answers from memory.
- [`_first_messages`](../src/rag_assistant/agent/rag_agent.py#L775) shows this search as if the model had asked for it. That is the format it knows from training.
- **What ends the loop?** A counter. After 3 searches (the first one counts), the model gets one last call without the tool.
- ⚠️ [`ANSWER_SETTINGS`](../src/rag_assistant/agent/rag_agent.py#L71): a new setting that can change answers must be added here, or old answers stay in the cache.
- **Newer than the drawing:** with `ASK_USER=true`, [`_ask_user`](../src/rag_assistant/agent/rag_agent.py#L678) stops the graph with a question for you, and your reply goes back to `first_search`. [paused_questions.py](../src/rag_assistant/agent/paused_questions.py) keeps the stopped graph in PostgreSQL. Off by default: [ADR 0003](adr/0003-pause-and-resume.md) says why.

**In short**
- The model decides one thing: answer now, or search again.
- Everything else is code: the first search, the limit, the check, what is saved.
- Four side exits: a fixed text, or an answer that was checked and saved earlier.

<details><summary>Answer</summary>

A fixed message that says a valid answer with sources was not possible. The model's text is dropped, even if it was right. The project prefers no answer to one that nobody can check.
</details>

---

## Part 5. Cache and index version

A new answer takes about a minute on a laptop, so don't make the same one twice. And notice when the documents change.

![An answer's cache key is made from the question, the index version, the prompt and the settings. Redis either has it or not](images/reading/07-cache.svg)

**Guess first:** you add a new document. Who deletes the old answers from the cache?

### 23. versions.py
[src/rag_assistant/cache/versions.py](../src/rag_assistant/cache/versions.py) · 27 lines

Version numbers inside the cache keys. The comment at the top shows what the keys look like.

- Raise a number when the code changes in a way the key can't see.

### 24. serializers.py
[src/rag_assistant/cache/serializers.py](../src/rag_assistant/cache/serializers.py) · 65 lines

Python values to bytes and back.

- JSON for answers, raw numbers for vectors. Never `pickle`: loading a pickle can run code.

### 25. fail_fast.py
[src/rag_assistant/cache/fail_fast.py](../src/rag_assistant/cache/fail_fast.py) · 64 lines

A circuit breaker for Redis.

- Without it, every command takes about 8 seconds to fail when the Redis container is stopped.
- After the first failure, all commands fail at once. A background thread tries every second and opens the way again.

### 26. backends.py
[src/rag_assistant/cache/backends.py](../src/rag_assistant/cache/backends.py) · 193 lines

The cache itself.

- [`make_key`](../src/rag_assistant/cache/backends.py#L21): several texts in, one hash out.
- [`RedisCache.get_many`](../src/rag_assistant/cache/backends.py#L73): one round trip for many keys. If Redis is down, everything is a miss, never an error.
- [`create_cache`](../src/rag_assistant/cache/backends.py#L175): a lifetime of 0 turns a cache off.

### 27. embedder.py
[src/rag_assistant/cache/embedder.py](../src/rag_assistant/cache/embedder.py) · 62 lines

The embedder from file 10 with a cache in front. The decorator pattern.

- Same methods as file 10, so search and ingest don't know that it is there.
- [`embed`](../src/rag_assistant/cache/embedder.py#L29) asks the cache for all texts and sends only the missing ones to the model.

### 28. index_sync.py ⭐
[src/rag_assistant/retrieval/index_sync.py](../src/rag_assistant/retrieval/index_sync.py) · 134 lines

Tells every process that the index has changed.

![The worker writes chunks to ChromaDB and publishes the index version in Redis. Each API process compares it before a chat and loads the index again when it differs](images/reading/08-index-version.svg)

- **The problem:** each process holds the index in memory. When the worker writes new chunks, the API doesn't see them.
- **The answer:** a version in Redis, like an ETag. [`publish`](../src/rag_assistant/retrieval/index_sync.py#L68) writes it, [`ensure_fresh`](../src/rag_assistant/retrieval/index_sync.py#L83) compares it before each chat.
- Now read [`reopen` in file 11](../src/rag_assistant/retrieval/store.py#L177).
- If loading fails, the API keeps answering from the old index.

**In short**
- Don't delete from a cache. Change the key, and let the old entry expire.
- A broken cache makes the app slower, never wrong.
- One hash of all chunk IDs does two jobs: it is part of the cache key, and it tells the processes to load again.

<details><summary>Answer</summary>

Nobody. The index version is part of the key, so new questions look for a new key. Redis removes the old entry after 7 days.
</details>

---

## Part 6. Background jobs

Ingest can take minutes, and nobody should wait that long for an HTTP answer. So the API only writes down the job, and a worker does it.

![An ingest job goes from the queue to the claimed list and ends as done or failed. A job whose worker died goes back to the queue. An admin can retry a failed job](images/reading/09-queue.svg)

**Guess first:** the worker crashes in the middle of a job. Is the job lost?

### 29. queue.py ⭐
[src/rag_assistant/jobs/queue.py](../src/rag_assistant/jobs/queue.py) · 392 lines

A small job queue made of Redis keys. **Analogy:** SQS, with its in-flight messages and dead-letter queue.

- [`Job`](../src/rag_assistant/jobs/queue.py#L47): one job and its status. [`JobQueue`](../src/rag_assistant/jobs/queue.py#L121): what a queue must do. [`RedisJobQueue`](../src/rag_assistant/jobs/queue.py#L192): how.
- Read the comment in `RedisJobQueue`: it lists every key. Then [`submit`](../src/rag_assistant/jobs/queue.py#L243) → [`claim`](../src/rag_assistant/jobs/queue.py#L249) → [`finish`](../src/rag_assistant/jobs/queue.py#L272) → [`requeue_abandoned`](../src/rag_assistant/jobs/queue.py#L363).
- [`claim`](../src/rag_assistant/jobs/queue.py#L249) moves the ID from one list to another in **one** step (`LMOVE`). There is no moment when the job is in neither.

### 30. sampler.py
[src/rag_assistant/jobs/sampler.py](../src/rag_assistant/jobs/sampler.py) · 56 lines

Every 15 seconds: how many jobs wait, and how old is the oldest?

- It runs in the API too, not only in the worker. A dead worker can't report that it is dead.

### 31. worker.py
[src/rag_assistant/jobs/worker.py](../src/rag_assistant/jobs/worker.py) · 256 lines

Takes a job, runs file 12, saves the result. Then the next one.

- [`run_once`](../src/rag_assistant/jobs/worker.py#L74) for one job, [`_run`](../src/rag_assistant/jobs/worker.py#L127) for what can go wrong, [`run`](../src/rag_assistant/jobs/worker.py#L167) for the loop.
- **Exactly one worker.** This ChromaDB setup allows only one process that writes.
- A crash is tried again, 3 runs at most. An error is not: it goes on the dead-letter list, and an admin decides.
- ⚠️ Nothing stops a job that hangs, and it blocks all others. You can only see it in the metrics.

**In short**
- Answer 202 at once, do the work later.
- A job runs at least once. That is only safe because ingest can run twice without harm (file 12).
- Same Redis, two rules: a cache may lose data, a queue may not. With Redis down, chat goes on, but ingest answers 503.

<details><summary>Answer</summary>

No. Its ID is still in the claimed list. When the worker starts again, it puts the job back at the front of the queue.
</details>

---

## Part 7. Logs, metrics, time

How you find out what happened. Five short files that all others use.

![One request gets an ID and a timer. Each step is measured. The result goes to log lines and to metrics](images/reading/10-observability.svg)

**Guess first:** why is the user's ID in the logs, but never a label in the metrics?

### 32. context.py
[src/rag_shared/observability/context.py](../src/rag_shared/observability/context.py) · 56 lines

The request ID and the step times of the current request.

- `ContextVar` is a variable with one value per request. So nobody has to pass the ID through every function.
- An ID from the client is accepted only if it is short and has safe characters.

### 33. metrics.py
[src/rag_shared/observability/metrics.py](../src/rag_shared/observability/metrics.py) · 244 lines

All counters and histograms for Prometheus, in one place.

- Read the list of names, then skip the `record_...` functions.
- [`_create_label_values`](../src/rag_shared/observability/metrics.py#L136): every value starts at 0. Otherwise the first failure would not show as a change.

### 34. timing.py
[src/rag_shared/observability/timing.py](../src/rag_shared/observability/timing.py) · 30 lines

`with timed("llm"):` measures a block, for the log and for the metrics.

- It also counts blocks that fail. A slow timeout is worth seeing.

### 35. logs.py
[src/rag_shared/observability/logs.py](../src/rag_shared/observability/logs.py) · 73 lines

One JSON object per log line. The request ID is added by itself.

- The rule at the top: IDs, counts and lengths. **Never** the question, the answer or a token.

### 36. deadline.py
[src/rag_shared/observability/deadline.py](../src/rag_shared/observability/deadline.py) · 46 lines

One time budget (180 seconds) for the whole request. Like a context deadline in Go.

- The endpoint sets it. Before each call, file 19 asks how much is left.

This is what it looks like in Grafana. The average time per step shows where to look first: the LLM needs 1.45 minutes, everything else together about 2 seconds.

<img src="images/grafana-dashboard.png" alt="Grafana dashboard with the number of chats, cache hit ratio, latency per step and the API logs" width="760">

**In short**
- Logs answer "what happened to this request?". Metrics answer "how is the system doing?".
- One ID connects the page, the API and the log lines.

<details><summary>Answer</summary>

Each different label value makes a new time series, and Prometheus keeps them all in memory. A thousand users would mean a thousand series for each metric. A log line costs the same whatever is in it.
</details>

---

## Part 8. Login

Who is asking, and may they do this? For more detail and experiments, see the [login guide](auth-reading-guide.md).

![Three tables: users, auth_sessions, refresh_tokens. The access token is checked by signature and then in PostgreSQL. The refresh token works once](images/reading/11-login.svg)

**Guess first:** you log out. Your access token is valid for another 10 minutes. Does it still work?

### 37. models.py (database)
[src/rag_shared/db/models.py](../src/rag_shared/db/models.py) · 163 lines

Three tables: [`User`](../src/rag_shared/db/models.py#L34), [`AuthSession`](../src/rag_shared/db/models.py#L58) (one login on one device), [`RefreshToken`](../src/rag_shared/db/models.py#L79).

- Used refresh tokens are kept. Without the old row, nobody could see that a token was used twice.
- ⚠️ `failed_login_count` and `locked_until` exist, but no code uses them yet. So there is no limit on wrong passwords.

### 38. engine.py
[src/rag_shared/db/engine.py](../src/rag_shared/db/engine.py) · 40 lines

The connection pool: 5 connections, 5 more when needed, 5 seconds of waiting at most.

- `hide_parameters=True` keeps emails and password hashes out of the logs.

### 39. passwords.py
[src/rag_shared/auth/passwords.py](../src/rag_shared/auth/passwords.py) · 27 lines

Hashes passwords with Argon2id, which is slow on purpose.

- [`DUMMY_HASH`](../src/rag_shared/auth/passwords.py#L19): for an unknown email it checks a fake hash. Otherwise a fast answer would tell a stranger that this email has no account.

### 40. tokens.py
[src/rag_shared/auth/tokens.py](../src/rag_shared/auth/tokens.py) · 76 lines

Makes and reads both tokens.

- [`create`](../src/rag_shared/auth/tokens.py#L34) and [`read`](../src/rag_shared/auth/tokens.py#L50): the access token is a JWT. It is **signed, not encrypted**: everyone can read it, nobody can change it.
- [`hash_refresh_token`](../src/rag_shared/auth/tokens.py#L73): a fast hash is enough here, because nobody can guess 256 random bits.

### 41. permissions.py
[src/rag_shared/auth/permissions.py](../src/rag_shared/auth/permissions.py) · 39 lines

Which role may do what.

- Routes ask for a permission (`corpus:manage`), not for a role. A new role is then one new line here.
- ⚠️ Only `corpus:manage` is checked in the code. Taking `chat:use` away from a role changes nothing.

### 42. service.py ⭐
[src/rag_shared/auth/service.py](../src/rag_shared/auth/service.py) · 276 lines

The rules of the login. Read it in this order:

1. [`_LOGIN_COUNTS`](../src/rag_shared/auth/service.py#L31): one rule for "is this login still good?".
2. [`log_in`](../src/rag_shared/auth/service.py#L50): it closes the database session **before** the slow password check, and opens a new one after. So a slow check never holds a connection.
3. [`find_principal`](../src/rag_shared/auth/service.py#L163): runs on every request.
4. [`refresh_login`](../src/rag_shared/auth/service.py#L106): the hardest function here. A token that is used twice was copied, so the whole login ends.

**In short**
- The token says who you are. The database says if that still counts.
- A short token for every request, a long one that works once.

<details><summary>Answer</summary>

No. Every request asks PostgreSQL if the login is still open, and a logout closes it. The price is one database query per request.
</details>

---

## Part 9. The HTTP API

Now everything is connected, and people come in. Many files, but most are short.

![The checks in front of one chat question: request ID, login, rate limit, chat slot, message, index version, agent. Each one can stop the request with its own status code](images/reading/12-http.svg)

**Guess first:** nine people ask at the same moment. What happens to the ninth?

### 43. rate_limit.py
[src/rag_assistant/security/rate_limit.py](../src/rag_assistant/security/rate_limit.py) · 90 lines

At most N requests per user per minute. Off by default (`RATE_LIMIT_PER_MINUTE=0`).

- One counter in Redis per user and minute. Redis is down? Everybody may pass.

### 44. concurrency.py
[src/rag_assistant/security/concurrency.py](../src/rag_assistant/security/concurrency.py) · 54 lines

At most 8 chats at once in this process.

- [`try_acquire`](../src/rag_assistant/security/concurrency.py#L37) never waits: you get a place, or a no.
- **Why:** the server has 40 threads, and a chat can hold one for minutes. Without a limit, chats would take them all.

### 45. application.py ⭐
[src/rag_assistant/application.py](../src/rag_assistant/application.py) · 252 lines

Builds every object once and connects them. You know all the names here by now.

- Read [`__init__`](../src/rag_assistant/application.py#L50) from top to bottom. It is dependency injection, written by hand.
- This is the only place that chooses: Ollama or Bedrock, with or without a cache.
- [`warm_up`](../src/rag_assistant/application.py#L203) loads the models in the background, so the first user doesn't wait for that.

### 46. versioning.py
[src/rag_shared/api/versioning.py](../src/rag_shared/api/versioning.py) · 16 lines

Every endpoint is under `/api/v1`. `version_prefix` finds that prefix in a request's path, for the metrics and for the `Location` of a job.

### 47. errors.py
[src/rag_shared/api/errors.py](../src/rag_shared/api/errors.py) · 274 lines

One format for every error.

- [`ErrorCode`](../src/rag_shared/api/errors.py#L35): clients look at the `code`, not at the text. A code is never renamed.
- [`ApiError`](../src/rag_shared/api/errors.py#L99): the only thing that a route raises.
- [`_handle_database_down`](../src/rag_shared/api/errors.py#L265): PostgreSQL is gone, so the answer is 503 ("try later") and not 401 ("you are logged out").

### 48. base.py
[src/rag_shared/api/base.py](../src/rag_shared/api/base.py) · 135 lines

Around every request of both APIs: an ID, one log line, the metrics.

- Read [`log_and_measure_requests`](../src/rag_shared/api/base.py#L70). The rest are its helpers.
- The metric uses `/api/v1/jobs/{job_id}`, not the real address. Otherwise every job would make a new time series.

### 49. schemas.py (shared)
[src/rag_shared/api/schemas.py](../src/rag_shared/api/schemas.py) · 19 lines

The bodies of login requests and answers, for both APIs.

### 50. schemas.py
[src/rag_assistant/api/schemas.py](../src/rag_assistant/api/schemas.py) · 107 lines

All other request and answer bodies of the chat API.

- A wrong request gets a 422 before your code runs. An internal field can't leak out, because only what is listed here is sent.

### 51. dependencies.py ⭐
[src/rag_assistant/api/dependencies.py](../src/rag_assistant/api/dependencies.py) · 174 lines

The checks that run before a route. Like middleware, but each route picks its own.

- [`current_principal`](../src/rag_assistant/api/dependencies.py#L144): logged in? [`require_client`](../src/rag_assistant/api/dependencies.py#L53): also under the rate limit? [`require_chat_slot`](../src/rag_assistant/api/dependencies.py#L92): a free place? [`require_permission`](../src/rag_assistant/api/dependencies.py#L165): allowed?
- [`get_application`](../src/rag_assistant/api/dependencies.py#L34): the one object from file 45.
- ⚠️ A new route without one of these is open to everybody, and nothing warns you.

### 52. chat.py ⭐
[src/rag_assistant/api/routes/chat.py](../src/rag_assistant/api/routes/chat.py) · 196 lines

`POST /chat`. The route that everything else is for.

- Short: load a new index if there is one, set the deadline, run the agent. The rest is errors and logs.
- `def`, not `async def`: the LLM call blocks, so it must run in a thread.
- The chat history is stored under `user ID:session ID`. A stolen session ID is useless for another user.
- ⚠️ Every `ValueError` becomes a 400, "your mistake". The embedder (file 10) raises `ValueError` too, so a fault in the server can look like a bad question.

### 53. conversations.py
[src/rag_assistant/api/routes/conversations.py](../src/rag_assistant/api/routes/conversations.py) · 127 lines

`GET /conversations`: your own recent chats. `GET /conversations/{session_id}`: one of them, to read again. `DELETE`: remove it.

- It answers 503 when Redis is down. An empty list would look as if your chats were gone.
- Somebody else's chat is a 404. The user's ID is part of the Redis key, so there is nothing to compare and nothing to forget.

### 54. jobs.py
[src/rag_assistant/api/routes/jobs.py](../src/rag_assistant/api/routes/jobs.py) · 94 lines

`GET /jobs/{id}`: how is my job doing?

- Somebody else's job gives a 404, not a 403. A 403 would tell you that it exists.

### 55. ingest.py
[src/rag_assistant/api/routes/ingest.py](../src/rag_assistant/api/routes/ingest.py) · 138 lines

`POST /ingest`: checks the path, puts a job in the queue, answers 202. Admins only.

- The path must stay inside `data/documents`. This stops `../../secrets`.
- Is your job for the same path still waiting? Then you get that one, not a second.

### 56. failed_jobs.py
[src/rag_assistant/api/routes/failed_jobs.py](../src/rag_assistant/api/routes/failed_jobs.py) · 114 lines

The list of failed jobs and the retry button. Admins only.

- The permission is on the router, so a route that is added here later is safe too.

### 57. auth.py
[src/rag_assistant/api/routes/auth.py](../src/rag_assistant/api/routes/auth.py) · 93 lines

Login, refresh, logout. Thin: the rules are in file 42.

### 58. health.py
[src/rag_assistant/api/routes/health.py](../src/rag_assistant/api/routes/health.py) · 93 lines

For machines: is it alive, is it ready, what are the numbers?

- `/health` answers from memory, so it works even when all threads are busy.
- `/ready` checks the index, the LLM and the database. With Bedrock it only checks that AWS credentials exist, not that the model answers.

### 59. main.py
[src/rag_assistant/api/main.py](../src/rag_assistant/api/main.py) · 180 lines

Starts and stops the API, and adds the routes.

- [`lifespan`](../src/rag_assistant/api/main.py#L43): what happens at the start, then `yield`, then what happens at the end.
- [`_start_ingest_worker`](../src/rag_assistant/api/main.py#L107): in thread mode the worker lives in the API process. With several API processes it refuses to start, because only one may write.

### 60. worker.py (process)
[src/rag_assistant/worker.py](../src/rag_assistant/worker.py) · 22 lines

The same worker as its own program. Docker on your machine uses this, the server on AWS uses the thread.

**In short**
- Cheap checks first, the expensive agent last.
- 401: who are you? 403: you may not. 429: you ask too much. 503: we can't right now.
- One place builds everything (file 45). The routes only call it.

<details><summary>Answer</summary>

A 503 with `Retry-After: 5`, at once. By default 8 chats run at the same time in one process. The ninth doesn't wait in a line, because waiting would hold a thread too.
</details>

---

## Part 10. The page and the admin project

A page in the browser and a script: two ways to keep a token safe.

![A page keeps the access token in memory and the refresh token in an HttpOnly cookie, and the API checks the Origin header. A script keeps both tokens itself and sends a header](images/reading/13-two-clients.svg)

**Guess first:** why does the API check which website a cookie login comes from, and not where a request with a token in a header comes from?

### 61. The page
[web/chat/src/](../web/chat/src/) · about 1,600 lines of React. Read three files:

- [login.ts](../web/shared/api/login.ts) (137 lines, shared with the portal). [`fetchLoggedIn`](../web/shared/api/login.ts#L121): on a 401 it gets a new token and tries once more. [`alone`](../web/shared/api/login.ts#L49): one tab at a time, because a refresh token works once.
- [conversation.ts](../web/chat/src/conversation.ts) (191 lines). The questions and answers on the page. When the login ends in the middle of a question, the question waits for the same person.
- [Answer.tsx](../web/chat/src/components/Answer.tsx) (172 lines). One answer with its sources. It shows no pictures and no links: a text hidden in a document could use them to send your chat away. [`linkCitations`](../web/chat/src/lib/citations.ts) turns `[[chunk_id]]` into `[1]`, and `answerAsText` is what the copy button copies.

<img src="images/chat-login.png" alt="The login page of the chat, with the form for a one-time code open" width="480">

### 62. config.py (admin)
[src/rag_admin/config.py](../src/rag_admin/config.py) · 42 lines

Four settings. Its own secret for tokens, so neither API can sign tokens for the other.

### 63. dependencies.py (admin)
[src/rag_admin/api/dependencies.py](../src/rag_admin/api/dependencies.py) · 111 lines

The database, the tokens, and one extra check.

- [`require_portal_origin`](../src/rag_admin/api/dependencies.py#L61): only the portal's own address may use the cookie.

### 64. browser_auth.py
[src/rag_admin/api/routes/browser_auth.py](../src/rag_admin/api/routes/browser_auth.py) · 72 lines

Login for the portal. The refresh token is only ever in a cookie. The [chat API has the same three routes](../src/rag_assistant/api/routes/browser_auth.py) for its page.

- [`RefreshCookie`](../src/rag_shared/api/browser_login.py#L59), in the shared package, sets it: `HttpOnly` (scripts can't read it), `Secure` (only HTTPS), `SameSite=Strict` (not for other websites).
- An active user who is not an admin gets the same answer as for a wrong password.

### 65. main.py (admin)
[src/rag_admin/api/main.py](../src/rag_admin/api/main.py) · 55 lines

Like file 59, but small: no models, no Redis, no worker.

### 66. cli.py
[src/rag_admin/cli.py](../src/rag_admin/cli.py) · 60 lines

One command, `local-rag-admin auth cleanup`. It deletes old logins to save space.

**In short**
- Both pages keep the short token in memory and the long one in a cookie that scripts can't read.
- A cookie needs protection against other websites (CSRF).
- The admin project has more routes than this guide shows: users, audit log and usage.

<details><summary>Answer</summary>

A browser sends cookies by itself, also when another website starts the request. It never adds a header with a token by itself.
</details>

---

## Part 11. Measuring search

You change the chunk size. Is search better now? Don't guess, measure.

**Guess first:** before your change, search found the passage for 29 of 33 questions. After it, 30. Is it better?

### 67. evaluation.py
[src/rag_assistant/evaluation.py](../src/rag_assistant/evaluation.py) · 185 lines

Runs known questions and checks if search finds the passage that was marked as the right one.

- [`evaluate_retrieval`](../src/rag_assistant/evaluation.py#L39) is the main function, [`is_relevant`](../src/rag_assistant/evaluation.py#L22) decides if a chunk holds the passage.
- Three numbers, with the scores saved in `data/evaluation/baseline.json`:

  | Number | Question | Now |
  |---|---|---|
  | Hit@6 | For how many questions is a right passage among the 6? | 29 of 33 (88%) |
  | Recall@6 | How many of all right passages were found? | 35 of 43 (81%) |
  | MRR | How high is the first right one? 1st = 1, 2nd = 1/2, 3rd = 1/3 | 0.72 |

- [`compare_reports`](../src/rag_assistant/evaluation.py#L83) refuses to compare two runs with different questions.

### 68. evaluate.py
[tools/evaluate.py](../tools/evaluate.py) · 75 lines

The command for file 67. It needs no LLM, but it loads the models and takes about 1.5 minutes.

```powershell
uv run --no-sync python tools/evaluate.py --compare data/evaluation/baseline.json
```

**In short**
- It measures **search**, not the answers. Nothing measures the answers yet.

<details><summary>Answer</summary>

You can't tell. One question of 33 can be luck. Look at `newly_missed` too: maybe two questions got better and one got worse. A small set like this shows harm better than it proves a gain.
</details>

---

## The whole trip

One question through all parts. If you can tell this story without the drawing, you know the project.

![One question from the browser through the API, the agent, search, the LLM and the citation check, and back to the page](images/reading/14-whole-trip.svg)

---

## Summary

**Ten ideas to keep**

1. The code doesn't trust the model. It checks every answer (18, 22).
2. The code does the first search, always (22).
3. Two searches, merged by rank, then a slow and good sort (15).
4. A chunk has one topic and says where it comes from (9).
5. An ID made from the content makes repeated work safe (8, 12).
6. Don't delete from a cache, change the key (26).
7. One version number keeps all processes on the same index (28).
8. Slow work goes to a queue, and one worker does it (29, 31).
9. The token says who you are, the database says if that counts (42).
10. When the server is full, say no at once (44).

**What still works when something is down?**

| Down | Chat | Loading documents |
|---|---|---|
| Redis | Works, without cache, history and rate limit | 503: a job must not get lost |
| PostgreSQL | 503: nobody can be checked | 503 |
| The LLM | Error, but saved answers and small talk work | Works |
| The worker | Works, with the old index | Jobs wait in the queue |

**After the code**

- [Login guide](auth-reading-guide.md): part 8 again, with experiments and what is still missing.
- [ADR 0001](adr/0001-api-contract.md) and [ADR 0002](adr/0002-login-replaces-api-keys.md): why the API and the login are built this way.
- [docker-compose.yml](../docker-compose.yml): which programs run together on your machine.
- [release.yml](../.github/workflows/release.yml) and [infra/](../infra/): how a version gets to AWS.
- [rag-evaluation.md](plans/rag-evaluation.md): the plan to measure the answers too.
