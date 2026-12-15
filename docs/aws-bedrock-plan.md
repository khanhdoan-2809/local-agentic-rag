# Plan: AWS Bedrock + deployment

Branch: `feat/bedrock`. Simple first, one phase at a time. Each phase ends with a "Done when" check.

| # | Phase | Required? | Size | Status |
|---|---|---|---|---|
| 1 | IaC with Terraform | Required | M | ✅ Code · ⬜ Not applied |
| 2 | CD with GitHub Actions + SSM | Required | M | ✅ Code · ⬜ Never ran |
| 3 | Bedrock chat | **Required** | M | ✅ Code · ⬜ Not on a server |
| 4 | Hardening | Recommended | S | ✅ Code · ⬜ Checks after first apply |
| 5 | Cost and observability | Recommended | S | ⬜ |
| 6 | Bedrock embeddings | Optional | M | ⬜ |
| 7 | HTTPS and domain | Optional | S–M | ⬜ |

Order: 4 → 5 is the useful core. Do 6 and 7 only if you want them.

**Status check (13 Dec 2026):** the code for Phases 1–3 is done, but nothing has been applied:
- The AWS account has none of this project's resources, and no Terraform state exists.
- No GitHub repository variables are set, and no `deploy` job has ever run (the last release, v0.2.0, came before it).
- `terraform plan` shows **8 to add, 0 to change, 0 to destroy**.
- `github_oidc.tf` now *reads* the account's GitHub OIDC provider, which another project already created. Creating a second one would fail: an account can have only one.

- **Bedrock is blocked for this account:** every call fails with `Access to Bedrock models is not allowed for this account`. The account's on-demand quotas for Nova Micro and Nova Lite are **0** (AWS default: 2,000 requests and 4M tokens per minute), and they are not adjustable in Service Quotas. Fix: an AWS Support case (Account and billing). Until then, chat works only with `LLM_PROVIDER=ollama` locally.
- **Region: `ap-southeast-1` (Singapore)** for the server and Bedrock. The Terraform state bucket stays in `us-east-1` (only Terraform reads it). The Singapore quota for the APAC Nova profile is **0** too.
- **Cheapest config (13 Dec 2026, Singapore prices):** `t3a.medium` + 4 GB swap (~$34/month instead of ~$77 for `t3.large`), `cpu_credits = "standard"`, and Nova Micro through `apac.amazon.nova-micro-v1:0` ($0.047 / $0.188 per 1M tokens instead of Lite's $0.081 / $0.324). The API measured ~2.9 GB peak RAM with both models loaded. Nova Micro is not tested with the agent yet, because of the quota.

**Since nothing exists yet:** 4.4 (IAM) and 4.6 (S3 state) are easiest *before* the first `apply`: there is no running chat to break and no state to migrate. 4.6 is done; the state bucket is ready.

---

## Phase 1: IaC with Terraform ✅ code · ⬜ not applied

**Goal:** create the AWS resources as code in `infra/`.

**Why Terraform:** `terraform plan` shows the diff before anything changes (like reviewing a DB migration), small language, no extra setup (CDK needs Node + bootstrap; CloudFormation YAML is long).

- [x] `versions.tf`, `variables.tf`, `outputs.tf`: provider, inputs, outputs
- [x] `ec2.tf`: Amazon Linux 2023, `t3a.medium` (cheapest that fits; was `t3.large`) + 4 GB swap, 30 GB, Docker + Compose at first boot, IMDSv2 with hop limit 2
- [x] `iam.tf`: server role with `bedrock:InvokeModel` + SSM managed instance
- [x] `network.tf`: only `my_ip` can reach 8000 (API) and 8501 (UI); no SSH
- [x] `terraform.tfvars`, state files git-ignored

- [ ] `terraform apply`: not run yet (see the status check)

**Done when:** `aws ssm start-session` works, and on the server `aws bedrock-runtime converse ...` returns a reply.

---

## Phase 2: CD with GitHub Actions + SSM ✅ code · ⬜ never ran

**Goal:** every release tag deploys itself to the server.

- [x] `infra/github_oidc.tf`: `rag-github-deploy` role (only `v*` tags, only `ssm:SendCommand` to this server), using the account's shared GitHub OIDC provider
- [x] `deploy/compose.prod.yml`: published images (`IMAGE_TAG`), data in Docker volumes, Redis not exposed
- [x] `release.yml`: `deploy` job after `publish-images` → OIDC login → SSM: download compose file, `pull`, `up -d`, wait for `/health`
- [ ] One-time server setup: `/opt/rag/.env` (secrets), `/opt/rag/documents` (needs the server first)
- [ ] GitHub repository variables: `AWS_DEPLOY_ROLE_ARN`, `AWS_REGION`, `EC2_INSTANCE_ID` (not set; values come from `terraform output`)
- [x] README: "Deploy to AWS" section

**Done when:** a tag push ends with a green `deploy` job and `http://<public_ip>:8000/health` answers.

**Known gap:** chat did not work on the server (no Ollama there). Fixed in Phase 3.

---

## Phase 3: Bedrock chat (required) ✅ code · ⬜ not on a server

**Goal:** `LLM_PROVIDER=bedrock` sends the agent's LLM calls to Bedrock. Ollama keeps working locally.

**Idea:** the agent speaks OpenAI format. A small adapter translates it to the Bedrock **Converse API** and back, so the agent loop does not change.

- [x] 3.1 `pyproject.toml`: add `boto3`, then `uv lock`
- [x] 3.2 `config.py`: `llm_provider`, `aws_region`, `bedrock_model_id`, a `chat_model` property; fail fast on a bad `.env`
- [x] 3.3 `agent/bedrock_llm.py` (new): `BedrockChatClient.complete(messages, tools)` with the same interface as `OllamaChatClient`
  - system message → `system=` field (mid-conversation system note → user text)
  - `role: tool` → `toolResult` block in a user message
  - `arguments` JSON string ↔ `input` JSON object
  - `toolConfig` is required whenever the history has tool calls (also on the final "answer now" call)
  - no retries, `read_timeout = LLM_TIMEOUT_SECONDS`, timeout → `TimeoutError` (API returns 504)
- [x] 3.4 `agent/__init__.py`, `application.py`: choose the client from `LLM_PROVIDER`
- [x] 3.5 `rag_agent.py`: answer cache key uses `chat_model` (otherwise Bedrock may return Ollama's cached answers)
- [x] 3.6 `api.py`: logs and `/health` use `chat_model`; `/ready` checks AWS credentials when the provider is Bedrock
- [x] 3.7 `tests/test_bedrock_llm.py` (new): test the translation only, no AWS calls
- [x] 3.8 `.env.example` + README: new settings; remove the "chat does not work yet" note
- [ ] 3.9 (needs the server) Server `.env`: add `LLM_PROVIDER=bedrock`, `AWS_REGION`, `BEDROCK_MODEL_ID`; release a tag; ingest once

**Done when:** `pytest` passes, `local-rag ask` works locally with Bedrock, and the server UI answers with citations.

**How it breaks:**

| Symptom | Cause |
|---|---|
| `AccessDeniedException` | Model access not enabled, or wrong region |
| `ValidationException` about tool use | The model does not support tool calling: pick another |
| `ValidationException` about the model ID | Use the inference profile ID (e.g. `us.…`) |
| `ThrottlingException` → 500 | Bedrock quota; handled in Phase 5 |
| Old answers after switching | Cache key still uses `ollama_model` (step 3.5) |

---

## Phase 4: Hardening (recommended) ⬜ Next

**Goal:** remove the "simple first" shortcuts from Phases 1–3, one small step at a time.

**Order:** simplest and safest first. Steps 4.1–4.3 only change files (4.3 is checked with `terraform plan`). 4.6 was done before the first `apply`, because no state existed yet. 4.4 needs an `apply`, and 4.5 a release.

| Step | What | Touches AWS? |
|---|---|---|
| 4.1 | Phase 3 leftovers ✅ | No |
| 4.2 | Terraform checks in CI ✅ | No |
| 4.3 | Make `terraform plan` boring ✅ (check after first apply) | `plan` only |
| 4.4 | Bedrock IAM: only your model ✅ (check after first apply) | Policy simulator |
| 4.5 | Deploy only tags on `master` ✅ (proven on next release) | Next release |
| 4.6 | Terraform state in S3 ✅ | New S3 bucket |

**Rule for every `plan`:** if it wants to *create* the server and roles, check that they really do not exist in AWS (`aws ec2 describe-instances --region ap-southeast-1 --filters Name=tag:Name,Values=local-agentic-rag`). If they exist, the state is missing: do not apply, or you get a second server. Today they do not exist, so "8 to add" is correct.

### 4.1 Phase 3 leftovers ✅

- [x] README "Set up the server once": add the Bedrock lines to the server `.env` example. Without them the server falls back to Ollama, which does not exist there:

  ```bash
  LLM_PROVIDER=bedrock
  AWS_REGION=ap-southeast-1
  BEDROCK_MODEL_ID=apac.amazon.nova-micro-v1:0
  ```

- [x] `api.py` `/ready`: for Bedrock it said `llm: ok` without checking anything. Now it checks that AWS credentials can be found (`boto3.Session().get_credentials()`), with no Bedrock call. It cannot see a missing model permission: that still shows up only in chat (see 4.4)

### 4.2 Terraform checks in CI ✅

**Why first:** it only reads files, and it catches mistakes in every later step.

- [x] Run `terraform fmt` in `infra/` once (it fixed `outputs.tf`)
- [x] `ci.yml`: a new job

  ```yaml
  terraform:
    name: Terraform fmt and validate
    runs-on: ubuntu-latest
    defaults:
      run:
        working-directory: infra
    steps:
      - uses: actions/checkout@v7
      - uses: hashicorp/setup-terraform@v4
      - run: terraform fmt -check -recursive
      - run: terraform init -backend=false
      - run: terraform validate
  ```

`-backend=false`: CI checks the code only. It never reads the state or logs in to AWS.

### 4.3 Make `terraform plan` boring ✅

Today some things can change the server without you touching the code:

| Today | What can happen | Fix |
|---|---|---|
| `ami` = latest Amazon Linux | AWS publishes a new image → plan says **must be replaced** → a new server, Chroma and model volumes gone | `ignore_changes = [ami]` |
| `user_data` | Any edit → stop/start → **new public IP** (no Elastic IP) | `ignore_changes = [user_data]` |
| Compose `latest` | Each new server gets a different Compose version | Pin the version |
| Provider `>= 6.0` | `init -upgrade` can pull a 7.x with breaking changes | `~> 6.0` |

- [x] `ec2.tf`, inside `aws_instance.server`:

  ```hcl
  lifecycle {
    # user_data runs only at first boot; a new AMI must not replace the server
    ignore_changes = [ami, user_data]
  }
  ```

- [x] `ec2.tf`: Compose URL `releases/latest/download/...` → `releases/download/v5.8.1/...` (the latest release, 27 Nov 2026). Check it matches the server: `docker compose version` in an SSM session
- [x] `versions.tf`: `required_version = ">= 1.11"` and provider `version = "~> 6.0"`
- [x] `infra/.terraform.lock.hcl`: AWS provider `6.75.0`, with checksums for every platform, so CI on Linux installs the same version (the `uv.lock` of Terraform providers)
- [ ] After the first `apply`: `terraform plan` → **No changes**. No extra `apply` needed: `lifecycle` and version pins change nothing in AWS

The pinned Compose version is only used by a new server. To upgrade the running one, run the same `curl` in an SSM session.

### 4.4 Bedrock IAM: only your model ✅

Before: `Resource = "*"`: the server could call every model in the account, including expensive ones. Done before the first `apply`, so no running chat could break.

- [x] `variables.tf`: `bedrock_model_id`, default `"amazon.nova-micro-v1:0"` (was Nova Lite; switched to the cheapest) (the same value as `BEDROCK_MODEL_ID` in the server `.env`)
- [x] `iam.tf` (the app only calls `converse`, which needs `InvokeModel`):

  ```hcl
  Action   = ["bedrock:InvokeModel"] # Converse needs this; we do not stream
  Resource = "arn:aws:bedrock:${var.region}::foundation-model/${var.bedrock_model_id}"
  ```

- [x] Checked with the IAM policy simulator (`aws iam simulate-custom-policy`, free, nothing created): `InvokeModel` on Nova Lite in us-east-1 → **allowed**; Nova Pro, Nova Lite in us-west-2, and streaming → **implicitDeny**
- [x] `terraform plan` shows the exact ARN
- [x] Moved to `ap-southeast-1` (Singapore has no on-demand Nova): the policy now allows the APAC profile `apac.amazon.nova-micro-v1:0` and `arn:aws:bedrock:*::foundation-model/amazon.nova-micro-v1:0`. The account ID comes from `data.aws_caller_identity`, so it is not in the repo. Simulator: the profile and Nova Micro in `ap-northeast-1` → **allowed**; Nova Lite (profile or direct) → **implicitDeny**
- [ ] After the first `apply`: ask a **new** question in the UI. An old one comes from the answer cache, and `/ready` never calls Bedrock, so both stay green even when access is denied
- [ ] Break it once: on the server, set `BEDROCK_MODEL_ID` to another model → `AccessDeniedException`. Put it back

For an inference profile ID (`apac.…`, `us.…`), allow both (done since the move to Singapore):
- `arn:aws:bedrock:${var.region}:<account_id>:inference-profile/us.amazon.nova-lite-v1:0`
- `arn:aws:bedrock:*::foundation-model/amazon.nova-lite-v1:0` (the profile sends calls to several regions)

### 4.5 Deploy only tags on `master` ✅

Before: any `v*` tag deployed, even one on an unmerged branch. OIDC cannot check this (for a tag, the token only says `ref:refs/tags/v1.2.3`), so the check goes in the workflow.

- [x] `release.yml`, job `check-version`: add `with: { fetch-depth: 0 }` to the checkout, then:

  ```yaml
  - name: Tag is on master
    run: |
      if ! git merge-base --is-ancestor "$GITHUB_SHA" origin/master; then
        echo "::error::$GITHUB_REF_NAME is not on master"
        exit 1
      fi
  ```

Every later job needs `check-version`, so a tag outside `master` publishes and deploys nothing.

- [x] Tested the same `git merge-base` check locally: `v0.1.0`, `v0.2.0` and master's tip **pass**; a commit only on `feat/bedrock` **fails**
- [ ] Next release: merge `feat/bedrock` into `master` first (2 commits and all of Phase 4 are not on `master` yet), then tag `master`

Later (optional): a GitHub Environment `production` with required reviewers. The OIDC `sub` then becomes `repo:<owner>/<repo>:environment:production`, so change `github_oidc.tf` in the same step.

### 4.6 Terraform state in S3 ✅

**Why:** a state that lives only on one laptop is like a database with no backup: lose the file and Terraform forgets what it created.

**Done before the first `apply`**, so there was no state to migrate.

- [x] Bucket `khanhdoan-2809-rag-tfstate` (us-east-1), created once with the CLI (Terraform cannot store its state in a bucket it creates itself):

  ```powershell
  aws s3api create-bucket --bucket khanhdoan-2809-rag-tfstate --region us-east-1
  aws s3api put-bucket-versioning --bucket khanhdoan-2809-rag-tfstate --versioning-configuration Status=Enabled
  ```

  Checked: versioning on, all four public-access blocks on, encrypted (AES256). The name uses the GitHub user, not the AWS account ID, because the repo is public.

- [x] `versions.tf`, inside `terraform { }`:

  ```hcl
  backend "s3" {
    bucket       = "khanhdoan-2809-rag-tfstate" # no variables allowed here
    key          = "local-agentic-rag/terraform.tfstate"
    region       = "us-east-1"
    encrypt      = true
    use_lockfile = true # lock file in S3, no DynamoDB table needed
  }
  ```

- [x] `terraform init` (plain, no migration) → `terraform plan` → **8 to add**. The plan wrote and removed `terraform.tfstate.tflock`, so locking works
- [ ] The first `apply` writes `local-agentic-rag/terraform.tfstate` to the bucket

**Already have a local state (another project, later)?** Back up `terraform.tfstate`, add the block, run `terraform init -migrate-state` → `yes`, check `plan` says **No changes**, then delete the local `terraform.tfstate*`.

**Done when:**
- CI has a green Terraform job
- `terraform plan` says **No changes**, and the state is in S3
- the server role can call only your model, and a new question in the UI still gets an answer with citations
- a tag outside `master` stops at `check-version`

**How it breaks:**

| Symptom | Cause |
|---|---|
| `plan` wants to **create** the server and roles, but they exist in AWS | No state in this folder: stop, do not apply |
| `plan` fails on `data.aws_iam_openid_connect_provider.github` | The account has no GitHub OIDC provider yet: create it once (README, step 1) |
| `plan`: `aws_instance.server must be replaced` | New Amazon Linux image and no `ignore_changes = [ami]` (4.3) |
| The server's public IP changed | A `user_data` change stopped and started it. Real fix: Elastic IP (Phase 7) |
| CI: `terraform fmt -check` fails | Run `terraform fmt` in `infra/` and commit |
| Chat: `AccessDeniedException` after 4.4 | The ARN does not match `BEDROCK_MODEL_ID` (region, `:0` suffix, or a `us.` profile ID) |
| UI answers, but Bedrock is broken | Answer cache hit. Ask a new question |
| Deploy: `Not authorized to perform sts:AssumeRoleWithWebIdentity` | A GitHub Environment was added, but the OIDC `sub` was not updated |
| `terraform init` fails on the bucket (`AccessDenied`, `NoSuchBucket`) | Your AWS CLI is on another account, or `bucket` / `region` in the backend block does not match the real bucket |
| `Error acquiring the state lock` | Another `plan`/`apply` is running, or a crashed one left `terraform.tfstate.tflock`. If nothing is running: `terraform force-unlock <lock ID>` |

---

## Phase 5: Cost and observability (recommended) ⬜

**Goal:** Bedrock bills per token, so make tokens and spend visible.

- [ ] 5.1 `bedrock_llm.py`: read `usage.inputTokens` / `usage.outputTokens`
- [ ] 5.2 `observability/metrics.py`: counter `rag_llm_tokens_total{direction}`
- [ ] 5.3 Logs: token counts per chat (never the text)
- [ ] 5.4 Terraform `aws_budgets_budget`: email alert above a monthly limit (e.g. $20)
- [ ] 5.5 `api.py`: `ThrottlingException` → 429/503 instead of 500

**Done when:** you know the average cost of one chat and a budget alert exists.

---

## Phase 6: Bedrock embeddings (optional) ⬜

**Goal:** replace local `all-MiniLM-L6-v2` with Titan Text Embeddings V2.

- [ ] 6.1 `BedrockEmbedder` behind `EMBEDDING_PROVIDER`, same `embed()` interface
- [ ] 6.2 New `CHROMA_COLLECTION` + `EMBEDDING_DIMENSION` (e.g. 512), then re-ingest (old and new vectors cannot be mixed)
- [ ] 6.3 `local-rag eval` before and after: compare Hit@K and MRR, keep the better one
- [ ] 6.4 IAM: allow the Titan model

**Trade-off:** smaller server and image, but a cost per ingested token and a network call per query (the embedding cache helps).

---

## Phase 7: HTTPS and domain (optional) ⬜

**Goal:** stop sending API keys over plain HTTP.

- [ ] 7.1 Elastic IP in Terraform + a domain pointing to it
- [ ] 7.2 Caddy container in `compose.prod.yml`: automatic HTTPS, routes to UI and API
- [ ] 7.3 Security group: open 80/443, close 8000/8501

---

## Later ideas (not planned)

- Documents in S3 instead of copying them to the server
- Bedrock rerank instead of the local cross-encoder
- Grafana / Prometheus on the server (configs already in `monitoring/`)
- Staging + prod environments (that is when Terraform modules pay off)
