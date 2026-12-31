# ADR 0003: Questions back to the user

Status: accepted, 2026-12-31. Off by default (`ASK_USER=false`)

## Problem

- The agent is one LangGraph graph that always runs to the end. When an answer depends on a fact only the user knows, it can only guess or list every case.
- A person can reply hours later, after a restart, or through another API process. So a waiting question can't live in the memory of one process.

## Decisions

| Decision | Why | Not chosen |
|---|---|---|
| The model asks through a tool, `ask_user`. The graph stops there with LangGraph's `interrupt()` and goes on with `Command(resume=...)` | The model already knows how to call a tool, and the graph keeps its place by itself | A second LLM call before every question that decides if a fact is missing: see the measurements |
| While a question runs, its checkpoint is in memory. Only a pause is copied to our own table `paused_questions` | Almost every question ends without a pause and should cost no database write. One table, one connection pool, our own rights and deletion | `langgraph-checkpoint-postgres`: writes for every question, four tables that the library changes itself, a second pool, and no deletion of old rows |
| The key is user + chat, and the user comes from the login | Nobody can continue another user's question | A random pause ID that the client sends back |
| After the reply the graph searches again with question + reply, and the new passages **replace** the old ones | A small model doesn't search again by itself. Ollama runs Qwen with 4,096 tokens and one search takes about 2,400 of them: two don't fit. An ingest in between can't leave old passages | Going on with the passages found before the pause |
| One question back per question: at most 300 characters of plain text, and nothing about passwords, codes or card numbers | This text reaches the user without a citation check, and a document could try to use it. The code lists the characters that are allowed, because Markdown also makes a link of `https:&#47;&#47;` | A list of what is forbidden |
| The answer after a reply is never cached | It is only right for that reply | |
| A pause saved by another `GRAPH_VERSION` or LangGraph version, or one that can't be read, is dropped | Its saved place in the graph may not exist any more. The reply is then a new question | Migrating saved states |
| Off by default | See the measurements | |

## Measurements (2026-12-31, local `qwen2.5:7b`)

| Test | Result |
|---|---|
| Tool `ask_user` on 5 unclear questions, 9 tries, with and without a rule in the prompt | Never called. It lists every case instead |
| One extra yes/no call "is a fact missing?" on 5 unclear questions | Asks for 5 of 5 |
| The same call on the 39 golden questions, which are all clear | Asks for 38 of 39, so it can't tell the difference |
| All 39 golden questions with `ASK_USER=true`, one repeat | Never asked, and 32 of 39 passed, as in the baseline. Two questions flipped: `law-limit-2026` got right, `law-insurance-tie` got refused. One repeat can't say if that is the longer prompt or chance |
| A real pause, with the model's call to `ask_user` written by hand: "how much of a bank may I own?" | Saved (14 KB), continued by another agent object from PostgreSQL, row deleted. The reply "a person" gave the right answer, 5%. "My company" gave a wrong one ("no rule"): search misses that passage, the known failure `law-shareholder-org` |

So the pause works, but this model can't decide when to use it. Amazon Nova Micro, the production model, is not tested.

## Consequences

- PostgreSQL now holds chat text, only while a question waits. Only `rag_chat` can read it. An expired row is ignored at once, but deleted only when the next question pauses.
- While a question waits, the next message is the reply, whatever it says. The chat page tells the user so.
- When PostgreSQL is down, a question can't pause: that chat fails. But every chat needs PostgreSQL for the login anyway.
- Raise `GRAPH_VERSION` in `paused_questions.py` when a node or the state changes. A test fails when their names change without it; a change inside a node is yours to remember.
- The same reply sent twice at once is answered twice, and is in the history twice, like any message sent twice.
- If PostgreSQL fails exactly when a finished pause is deleted, the next message is taken as a reply once more.
- Turning it on needs `deploy/create-tables.sql` first, and then `tools/evaluate_answers.py --compare data/evaluation/answer-baseline.json` with the model you use.
