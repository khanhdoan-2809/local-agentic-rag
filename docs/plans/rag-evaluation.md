# Plan: RAG evaluation

Status: **Phase 1 built 2026-12-24** on `feat/chunk-size-eval` (results in section 10). **Phase 2 built 2026-12-31** (`answer_evaluation.py`, `tools/evaluate_answers.py`): key facts, citations, a diagnosis per question, `--compare` and an answer baseline (section 11). Phases 3-4 not built. Written 2026-12-23. Tools decided 2026-12-24
(section 9).
Builds on: `master` at `80693e4` (queue observability merged).
Branch: `feat/rag-evaluation`.

## Goal

Answer two questions with numbers, before and after every change to retrieval, the
prompt or the model:

1. **Does search find the passage that answers the question?** (retrieval)
2. **Is the answer right, grounded in what it cites, and does it say "not found" when
   it should?** (answer)

Six rules keep it simple:

| Rule | Why |
|---|---|
| Label the **evidence**, never the chunk ID | `chunk_id = sha256(source\|page\|chunk_index\|text)`: change `CHUNK_WORDS` and every ID changes. That is an auto-increment ID used as a foreign key across a migration. Label a natural key instead: `source + page + short quote` |
| **Deterministic checks first**, LLM judge last | String and ID checks are free, fast and give the same result every run. A judge costs money, adds noise and must be calibrated |
| The eval **skips the answer cache and chat history** | A cache hit grades yesterday's answer. Build the agent with `answer_cache=None`, a `SessionStore` that keeps nothing, and a new `session_id` per question |
| Every run is **saved with its config** | A score without the config that produced it is a benchmark without the hardware spec |
| Compare **per question**, not only averages | The average can stay flat while 2 questions flip from pass to fail |
| The real-model eval stays **out of PR CI** | It needs bge-m3 (~2 GB) and an LLM. CI keeps the fake-model gate; the real eval is a local command |

## 1. What exists today

| Area | Today | Gap |
|---|---|---|
| Retrieval eval | `evaluation.py`: Hit@K and MRR, run by `tools/evaluate.py` | Labels are file names and the index holds 2 files, so a hit is nearly free. The score cannot drop when retrieval gets worse |
| Golden set | `data/evaluation/questions.json`: 8 questions, all answerable, one file each | No "not in the documents" questions, no multi-part, no cross-document. One question = 12.5 points |
| CI gate | `tests/test_evaluation.py`: fake models on 2 Markdown fixtures | Right for its job (catches chunking, BM25, RRF and wiring bugs). Keep it; don't turn it into a quality test |
| Answer eval | None (built since: section 11) | Nothing checks the answer, its citations, or that it says "not found" when it should |
| History | The report is printed to stdout | No saved runs, no baseline, no diff: no way to tell whether a change helped |

What the code already gives an eval for free:

- `AgentResult.sources` holds only citations that `_validate_citations` checked against
  retrieved chunks: citation metrics are a set comparison.
- Fixed fallback strings (`NOT_FOUND_MESSAGE`, `NO_VALID_CITATION_MESSAGE`,
  `NO_RESPONSE_MESSAGE`): abstention and failure rates are string equality.
- `activities` gives searches per question; `get_timings()` gives latency per step.
- PDF chunks carry `page` (counted from 1, as in `loaders.py`): finer labels are
  possible today.
- The `Retriever` and `ChatClient` Protocols plus `ScriptedLLM` and `FakeRetriever`
  in `tests/fakes.py`: every scorer can be unit-tested in CI in milliseconds.

## 2. How it works

```mermaid
flowchart TD
    G["Golden set v2<br/>questions + evidence labels"] --> R["Retrieval eval<br/>retriever.search(), no LLM"]
    G --> A["Answer eval<br/>AgenticRAG.run(), cache off"]
    R --> S["Score each question<br/>strings and IDs first, judge later"]
    A --> S
    S --> F[("Saved run<br/>metrics + config snapshot")]
    F --> C["Compare to baseline<br/>per-question pass/fail diff"]
```

## 3. Phase 1: make the retrieval eval able to fail (no LLM)

**3.1 Golden set v2.** Backward compatible: entries with only `expected_sources` keep
working. The page and quote below are real (checked in the PDF on 2026-12-23):

```json
{
  "id": "tt39-age-01",
  "question": "Cá nhân bao nhiêu tuổi thì đủ điều kiện vay vốn tại tổ chức tín dụng?",
  "type": "single_fact",
  "expected_sources": ["thong-tu-39-2016-cho-vay-hop-nhat-2026.pdf"],
  "evidence": [
    {
      "source": "thong-tu-39-2016-cho-vay-hop-nhat-2026.pdf",
      "page": 8,
      "quote": "từ đủ 18 tuổi trở lên"
    }
  ],
  "must_include": ["18 tuổi"]
}
```

| Field | Used by | Notes |
|---|---|---|
| `id` | both | Stable key for per-question diffs |
| `type` | both | `single_fact`, `multi_part`, `cross_doc`, `unanswerable` |
| `evidence` | both | One item per passage the answer needs. Empty for `unanswerable` |
| `must_include` | answer | Key facts, matched after normalization (section 4). An item that is a list holds the accepted spellings of one fact. Missing when no phrase separates a right answer from a wrong one |
| `reference_answer` | answer (Phase 3) | Only needed for the correctness judge |
| `origin` | both | `human` (default) or `synthetic` |

**3.2 Relevance rule.** One function, `is_relevant(chunk, evidence)`:

1. Same `source`, and the normalized `quote` is inside the normalized chunk text.
2. No quote: same `source` and same `page`.
3. No page: same `source` (today's behaviour).

**3.3 Metrics.**

| Metric | Formula | Answers |
|---|---|---|
| Hit@K | questions with ≥ 1 relevant chunk in the top K ÷ questions | Did search find anything useful? |
| MRR | mean of 1 / rank of the first relevant chunk (0 if none) | How high was it? |
| Recall@K | evidence items found in the top K ÷ evidence items | Did it find every passage a multi-part question needs? |
| File Hit@K | as today, kept as one extra line | How much the old label was hiding |

`unanswerable` questions are skipped by retrieval metrics and used in Phase 2.

**3.4 Grow to ~30 questions**, written by hand from the PDFs:

| Type | Count | Tests |
|---|---|---|
| `single_fact` | ~15 | The basic path; most have a number to check |
| `multi_part` | ~5 | The agent's second search (`MAX_AGENT_TOOL_CALLS`) |
| `cross_doc` | ~4 | Evidence from both the Luật TCTD and TT39 |
| `unanswerable` | ~6 | Saying `NOT_FOUND_MESSAGE` instead of guessing |

LLM-drafted questions only after a human check, tagged `"origin": "synthetic"`:
generated questions reuse the chunk's own words, which flatters BM25.

**3.5 Saved runs.**

- `tools/evaluate.py --save` writes `data/evaluation/runs/<date>-<git sha>.json`: the
  metrics, one row per question, and the config (embedding model, reranker,
  `CHUNK_WORDS`, `CHUNK_OVERLAP_WORDS`, every `*_TOP_K`, `RERANK_CANDIDATES`,
  `index_version`, dataset hash).
- `tools/evaluate.py --compare <run.json>` prints the change per metric and the
  questions that flipped. It refuses when the dataset hash differs and warns when
  `index_version` differs.
- Commit one `data/evaluation/baseline.json`; `data/evaluation/runs/` goes in
  `.gitignore`.

**3.6 Prove it can fail.** Run it with a deliberately worse config (e.g.
`FINAL_TOP_K=2`) and confirm the score drops. An eval that never goes red is a test
with no assertions. Chunk-size experiments ingest into a separate
`CHROMA_COLLECTION`, so the real index is not overwritten.

**Done when:** the score moves when retrieval changes, the baseline is committed,
and unit tests cover the relevance rule, Recall@K and the report diff.

## 4. Phase 2: answer eval with deterministic checks (the LLM runs, no judge)

`evaluate_answers(agent, dataset, repeats=3)` calls `agent.run(question,
session_id=<new uuid>)` for each question, on an agent built for the eval: no answer
cache, and a `SessionStore` that keeps nothing (no Redis writes).

| Metric | How (no judge) | Catches |
|---|---|---|
| Answer rate (answerable questions) | answer not in `FALLBACK_MESSAGES` | Over-refusing: "not found" when the answer is there |
| Correct abstention (`unanswerable`) | answer == `NOT_FOUND_MESSAGE` | Answering from general knowledge |
| Key facts | every `must_include` string in the normalized answer | Wrong numbers ("18 tuổi", "25%"); most legal questions have one |
| Citation precision | cited chunks matching gold evidence ÷ cited chunks | Real but irrelevant citations |
| Citation recall | evidence items covered by a citation ÷ evidence items | Half-answered multi-part questions |
| No-valid-citation rate | answer == `NO_VALID_CITATION_MESSAGE` | The model breaking the `[[id]]` format (watch this with Nova Micro) |
| Searches per question | count of `search_documents` activities | The loop wasting its budget |
| Latency p50 / p95 | `get_timings()` + wall clock | The eval doubles as a speed regression check |

Diagnosis per question, so a failure points at the part to fix:

| Retrieval hit? | Answer correct? | Meaning | Fix in |
|---|---|---|---|
| yes | yes | Works | — |
| no | no | Retrieval failure | Chunking, top-k, reranker |
| yes | no | Generation failure: had the evidence, used it wrong | Prompt, model, context format |
| no | yes | Found by the agent's second search, or answered from memory | Check its citations |

Details that matter:

- **Repeats.** Temperature is 0.1 in `llm.py` and `bedrock_llm.py`, and even 0 is not
  byte-for-byte deterministic. Run each question 3 times; report the mean and list
  flaky questions (pass in some runs, fail in others). Never assert exact answer text.
- **Normalization** before any string match: casefold, collapse whitespace, Unicode
  NFC. The PDFs extract as NFC (checked), but model output may not: "tuổi" in NFD
  does not equal "tuổi" in NFC.
- **Retrieval hit for the diagnosis.** `AgentResult` exposes only cited chunks, not
  everything retrieved. Simple first: reuse the Phase 1 result for the same question
  (the first search uses the question itself). Adding all evidence to `AgentResult`
  changes a model the API returns: run GitNexus `impact` first if that is ever needed.
- **Cost.** 30 questions × 3 repeats × up to 4 LLM calls ≈ 360 calls per run. Print
  the call count with the report.
- **Tests** with `ScriptedLLM` and `FakeRetriever`: a correct cited answer, a
  fabricated chunk ID, "not found" on an answerable question, an answer on an
  unanswerable one.

**Done when:** one command prints both layers, and the 3 worst questions can each be
traced to retrieval or generation.

## 5. Phase 3: LLM-as-judge, only for what strings cannot check

- **Faithfulness:** is every claim in the answer supported by the cited chunk text?
  Claim by claim: supported or unsupported.
- **Correctness** against `reference_answer`: pass, partial or fail. A 3-point scale is
  far more consistent than 1–10.
- **The judge is not the generator, and is stronger.** The generator is Nova Micro on
  Bedrock, so the judge is a larger Bedrock model through `BedrockChatClient` with a
  separate `JUDGE_MODEL_ID`. Not local Qwen 2.5 7B: weak on Vietnamese legal text,
  and models favour their own style.
- JSON output (`verdict`, `reason`), temperature 0. **Cache verdicts** with the
  project's `Cache`, keyed by answer hash, evidence hash, judge prompt version and
  judge model: a rerun pays only for answers that changed.
- **Calibrate before trusting it.** Grade ~20 answers by hand and measure agreement
  with the judge. Below ~85%, fix the judge prompt; don't believe the scores. Re-check
  whenever the judge prompt or model changes. The judge model is part of the run config.
- RAGAS and DeepEval have these metrics built in. Use RAGAS afterwards, as a library,
  to cross-check the faithfulness judge (section 9); building it first means knowing
  exactly what each number means.

## 6. Phase 4: make it a habit

- The fake-model CI gate stays, with fixture cases for the new scorers (an
  unanswerable fixture question, a fabricated citation).
- The real eval is `tools/evaluate.py` for now. Later, a manual `workflow_dispatch` job
  on Bedrock (GitHub OIDC already exists in `infra/github_oidc.tf`), caching the
  Hugging Face folder so bge-m3 is not downloaded on every run.
- Every PR that touches retrieval, the prompt or the model pastes the before/after
  table in its description. A change that does not move the number is reverted or
  justified.
- Online twin of the offline metrics: `rag_chats_total` has only a `cache_hit` label.
  An `outcome` label (`answered`, `not_found`, `no_valid_citation`, `no_response`;
  bounded) shows the same rates on real traffic in Grafana.

## 7. Files

| File | Change |
|---|---|
| `src/rag_assistant/evaluation.py` | Phase 1 stays one module. Split into an `evaluation/` package (dataset, retrieval, answers, judge, report) when Phase 2 lands |
| `tools/evaluate.py` | `--mode retrieval\|answers\|all --save --compare <run> --repeats N` |
| `data/evaluation/questions.json` | v2 schema, ~30 questions |
| `data/evaluation/baseline.json` | Committed baseline; `data/evaluation/runs/` ignored |
| `tests/test_evaluation.py` + new tests | Relevance rule, metrics, scorers, report diff |
| `README.md` | Evaluation section; "Good to know" says the eval does not check answers |

Per this repo's CLAUDE.md: GitNexus `impact` on `evaluate_retrieval` before editing
it (callers: `tools/evaluate.py`, `tests/test_evaluation.py`), and `detect_changes` before
committing.

## 8. How it breaks

| Failure | Effect | Guard |
|---|---|---|
| Labels too coarse | Score stuck at the top, regressions hidden (today) | Page and quote labels |
| Overfitting the golden set | Prompt tuned until 30 questions pass | ~10 held-out questions, run only before a merge |
| Quote split across a chunk boundary | False miss | Quotes of 3–8 words; read every miss by hand at first |
| Comparing different datasets or indexes | Meaningless deltas | `--compare` refuses on dataset hash, warns on `index_version` |
| Documents updated (consolidated "hợp nhất" texts get new versions) | Labels point at old pages | Version the dataset with the documents |
| Answer cache left on | Old answers graded | The eval builds its own agent with `answer_cache=None` |
| Judge model changed | Every score shifts silently | Judge model in the run config; recalibrate |

## 9. Tools decision (2026-12-24)

**Question:** should the eval use a platform such as MLflow, Langfuse or Arize Phoenix?

**Decision:** not for Phases 1–2. Own the metrics, rent the UI: the scoring code
lives in this repo and runs in CI; a platform, when added, only stores and shows
results and traces. The first platform will be **Phoenix** (local, self-hosted), fed
by OpenTelemetry spans. MLflow is skipped.

### What the tools are

| Kind | Examples | What it gives | Backend analogy |
|---|---|---|---|
| Metric library | RAGAS, DeepEval | Ready-made LLM-judge metrics as functions | A validation library |
| Experiment tracking | MLflow | Runs, parameters, metrics, a compare UI | A database of benchmark results |
| LLM tracing + eval platform | Langfuse, Phoenix (also LangSmith, Opik) | A trace per request, datasets, experiments, human grading, judges on live traffic | Jaeger/Tempo plus a test-report dashboard |

### Why no platform for Phases 1–2

- The metrics are specific to this app: the page+quote relevance rule, the fixed
  fallback strings, the output of `_validate_citations`. Every tool would need them
  written as custom scorers anyway; it would only store and display them.
- 30 questions fit in one JSON file, and their diff fits on one screen.
- A platform beats a JSON file at three things, none of them in Phase 1: browsing why
  an answer failed (the agent's searches, results and citations as a trace), a grading
  UI for calibrating the judge (Phase 3), and production traces.

### The options

| | Langfuse | Arize Phoenix | MLflow 3 |
|---|---|---|---|
| Self-hosting | v4: Postgres + ClickHouse ≥ 25.12 + blob storage. Documented minimum: 2 CPU / 4 GiB each for web, worker and Postgres, 2 CPU / 8 GiB for ClickHouse | One container, or `uvx arize-phoenix serve`; runs fully offline | One server, installed with pip |
| On the 4 GB EC2 box | Does not fit self-hosted; cloud only | Fine on a laptop; tight on the box next to the API, Redis and monitoring | Fits |
| Tracing | Yes (accepts OpenTelemetry) | Yes (OpenTelemetry / OpenInference) | Yes (MLflow Tracing) |
| Evals | Datasets, experiments, LLM judges, human grading | Datasets, experiments, LLM-judge evals | `mlflow.genai.evaluate(data, predict_fn, scorers)`, built-in and code scorers |
| License | Open source (MIT core) | Server: Elastic License 2.0 (free to self-host, not to resell as a service); client libraries Apache 2.0 | Apache 2.0 |
| Best when | A hosted production dashboard, prompt management, user feedback | Local-first, self-hosted, OpenTelemetry | Already tracking ML experiments, or on Databricks |

### What to use when

| When | Tool | Why |
|---|---|---|
| Phases 1–2 | None: plain Python, JSON runs, pytest | The metrics are ours; learn what each number means first |
| Phase 3 | RAGAS as a library (no server) | A second opinion on faithfulness. Check it on Vietnamese text first |
| Tracing a bad answer | Phoenix in Docker on a laptop | One container, offline: users' questions never leave the machine |
| Production on EC2 | Grafana Tempo next to Loki and Prometheus, or Langfuse Cloud if questions may leave the box | Self-hosted Langfuse is far bigger than the 4 GB box |
| Skipped | MLflow | Its strength, experiment tracking, is covered by saved JSON runs and Phoenix experiments. Reconsider on Databricks |

### How tracing gets in: OpenTelemetry through `timed()`

There is no tracing in the repo today. `observability.timed()` already wraps every step
(`embed`, `dense`, `bm25`, `rerank`, `context`, `llm`), so it is the one place
to also open an OpenTelemetry span. Phoenix, Langfuse and Tempo then all receive the
same traces, and switching between them is configuration: like coding against
SQLAlchemy instead of one database's driver.

- Ollama calls use the OpenAI SDK, which the platforms instrument automatically.
- Bedrock calls use boto3 `converse()`: check the available Bedrock instrumentor, or
  rely on the `timed()` spans.

### Consequences and risks

| Risk | Guard |
|---|---|
| A dashboard full of scores nobody trusts | Define the metrics (Phases 1–2) before adding any UI |
| Users' questions leave the box in traces | The laws are public, the questions may not be. A SaaS backend is an explicit decision, not a default |
| Vendor SDK decorators spread through the code | OpenTelemetry only, through `timed()` |
| Trace storage grows with traffic | Sample production traces |
| A platform's built-in judge prompts or models change | Pin the judge prompt and model in the run config (Phase 3) |

**Revisit when:** a second person grades answers (a grading UI starts paying off),
production traffic needs per-request traces, or the deployment outgrows the 4 GB box.

Sources (checked 2026-12-24):
[Langfuse ClickHouse requirements](https://langfuse.com/self-hosting/deployment/infrastructure/clickhouse),
[Langfuse production checklist](https://langfuse.com/resources/engineering/self-hosted-langfuse-production-checklist),
[Phoenix on GitHub](https://github.com/arize-ai/phoenix),
[MLflow 3 for GenAI](https://docs.databricks.com/aws/en/mlflow3/genai/).

## 10. Chunking results (2026-12-24)

`tools/compare_chunking.py`, 33 scored questions with 43 labelled passages. Hit,
Recall and MRR use the top results that fit in 1,150 words, so a setting cannot win by
sending more text. The last two columns are the app's real setting, 6 chunks.

| Setting (split by, words, overlap) | Chunks | Hit | Recall | MRR | Recall@6 | Words in 6 |
|---|---|---|---|---|---|---|
| words 120 / 25 | 913 | 94% | 86% | 0.654 | 74% | 698 |
| **words 180 / 35 (before)** | 615 | 85% | 79% | 0.694 | 79% | 1,021 |
| words 300 / 60 | 378 | 79% | 74% | 0.707 | 74% | 1,706 |
| article 120 / 25 | 947 | 94% | 88% | 0.708 | 79% | 614 |
| **article 180 / 35 (now)** | 658 | 91% | 86% | 0.723 | 81% | 851 |
| article 300 / 60 | 443 | 91% | 84% | 0.778 | 84% | 1,399 |

**Decision:** `CHUNK_BY=article`, size unchanged at 180 / 35.

- Splitting by article was better at all three sizes, on Hit (or equal), Recall and MRR.
- The three article sizes are within 2 passages of each other (36-38 of 43): too close
  to call. So the size stays.
- At 180 / 35 the change is 28 → 30 questions hit: 4 newly found, 2 newly missed
  (`tt39-refusal`, `both-collateral`). A real signal in one direction, not proof.

**Limits:**

- 25 of the 33 scored questions, and all 6 unanswerable ones, are `"origin":
  "synthetic"`: drafted by Claude, not yet checked by a person. The 8 human questions
  score 12 of 12 passages under every setting, so they cannot tell settings apart.
- The settings were chosen on the same questions that score them (no held-out set).
- `law-car` misses everywhere: the question says "CAR", the law says "tỷ lệ an toàn vốn
  tối thiểu". That needs query expansion or a glossary, not another chunk size.
- At least 3 of the 4 `cross_doc` questions miss a passage with every article setting: one
  search rarely finds passages in both laws. The agent's second search may; not measured.

**Not built from Phase 1:** a held-out set. `--save`
takes a file name; there are no automatic dated names.

## 11. First answer run (Phase 2, 2026-12-30)

`qwen2.5:7b` on the CPU, 39 questions, **one repeat**, index `a11fa49ce44d4788`: 28 minutes, 42.5 s per question
(p50), 84.3 s (p95). One repeat says nothing about how much the answers change from run to run.

| Type | Passed |
|---|---|
| `single_fact` | 18 of 23 |
| `multi_part` | 5 of 6 |
| `cross_doc` | 3 of 4 |
| `unanswerable` | 6 of 6 |
| All | 32 of 39 (82%) |

Key facts found 82%, citation precision 49%, citation recall 77%. No error, and no answer without a valid citation.

The 7 failures, read by hand:

| Cause | Questions |
|---|---|
| Search did not return the passage | `law-car`, `law-shareholder-org` (both wrong or refused), `tt39-refusal`, `both-collateral` (right, but the cited passage does not say it) |
| The passage was there, the model failed | `law-real-estate`, `law-sandbox` (refused), `law-limit-2026` (12% instead of 13%: it took the line for 2027) |

- **No second search ran in any question.** The 4 where the first search missed were asked again with every step
  printed: the model did not even try one. All 4 failed again, 3 of them in other words.
- **32 is too high.** `both-related-person` passed with a wrong answer: it lists the fields of the loan application, not who
  a related person is. It has no key fact. Three more passes hold a wrong or misleading sentence: `law-nonbank-limit`,
  `tt39-overdraft-revolving`, `tt39-language`. Key facts only check that the right thing is there, not that nothing wrong is.
  Phase 3 (the judge) is for that.

### The baseline (2026-12-31)

`data/evaluation/answer-baseline.json` is this run, with the diagnosis added by code. For all 7 failures the code names the same
part as the reading by hand: 4 `retrieval`, 3 `generation`.

```powershell
uv run --no-sync python tools/evaluate_answers.py --compare data/evaluation/answer-baseline.json
```

- **It is one repeat.** A question that flips between two runs may be chance: run it again with `--ids <id> --repeats 3`.
- **A diagnosis is a hint.** `retrieval` means that the first search missed at least one labelled passage. The agent
  could still have searched again.
- **`--compare` refuses** a run with other questions or only some of them, before the first question is asked. It prints
  which settings differ. A different `index_version` is in that list too: then the documents changed, not only the code.
- **Look at `counts` first.** Calls that failed, on a busy CPU for example, also count as "worse".
- **First use, 2026-12-31:** `ASK_USER=true` against this baseline. 32 of 39 again, with one question better and one worse:
  [ADR 0003](../adr/0003-pause-and-resume.md).
- **It belongs to the two old documents,** so since the next section both baselines are out of date.

### New documents, new labels (2026-12-31)

Commit `8e89c3e` replaced the law PDF and added 11 documents. The new PDF is not only another layout: it has the
changes of 2025. Checked by comparing the old and the new text around every labelled quote:

| Label | Change |
|---|---|
| 22 of the 23 quotes from the law | Only the page number: 1 to 15 pages earlier |
| `law-zero-interest` | **The answer changed.** Since 15 October 2025 the State Bank decides, not the Prime Minister |
| `none-deposit-insurance` → `tt05-deposit-limit` | Answered by Thông tư 05/2026: 350 million. Reworded: when a bank goes bankrupt, the Prime Minister may set another limit |
| `none-cic-history` → `tt15-cic-history` | Answered by Thông tư 15/2023, Điều 13: bad debt information may be given for at most 5 years after it ended |
| The other 4 "not in the documents" questions | Still no answer in the 13 documents |

Now 35 questions have an answer and 4 don't. With 4, one wrong "not found" is 25 points: add a few before trusting
`correct_abstention`.

**Next:** ingest the 13 documents, then make both baselines again. Until then `--compare` refuses, because the questions differ.
