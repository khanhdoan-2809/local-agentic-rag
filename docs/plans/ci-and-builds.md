# Plan: CI and builds

Status: **built and tested on a PC 2026-12-30** (results in section 9). Still open: the first run on
GitHub. Written 2026-12-30, after the security test of
the same day.
Builds on: `master` at `a6eef8e`.

## Goal

1. **A broken login or permission check can't be released.** Today no workflow runs `pytest`.
2. **The same commit always builds from the same code.** Today seven GitHub Actions and
   all UI packages can change without a commit here.
3. **A known vulnerability is noticed.** Today the weekly scan finds one and still ends green.

Nothing here touches AWS. Don't push a `v*` tag for it: that waits for M7.

## 1. What exists today

| Area | Today | Gap |
|---|---|---|
| Tests | 450 pass on your PC | CI runs lint, types, Docker builds and Terraform only |
| Actions | 7 of 8 pinned by tag (`@v7`) | A tag can be moved. In March 2026 that happened to `trivy-action`, which this repo uses |
| API packages | Locked in `uv.lock` | None |
| UI packages | Ranges in `ui/requirements.txt` | Each build takes the newest versions. A build today would get Streamlit 1.69.0, while the tests use 1.68.0 |
| `transformers` | 5.24.1 | CVE-2026-145808, fixed in 5.25.0. It is in `transformers serve`, which the app doesn't use |
| Image scan | Every Monday | `exit-code: "0"`: findings are only in the log |

**Tried on 2026-12-30**, in throwaway containers:

- A clean checkout on Linux, with new PostgreSQL and Redis containers and CI's own install
  command: **473 passed, 0 skipped, in 2 min 41 s**. The 23 extra tests are the UI tests,
  which are skipped on your PC because Streamlit isn't installed there.
- The UI image from step 3 builds, starts and answers its health check.
- `actionlint` accepts the job in step 1.

## 2. Order

| Step | Change | Files |
|---|---|---|
| 1 | Run the tests in CI | `ci.yml`, `README.md` |
| 2 | Pin the actions | The three workflows, `.github/dependabot.yml` |
| 3 | Lock the UI packages | `ui/requirements.in`, `ui/requirements.txt`, `ui/Dockerfile`, `ci.yml` |
| 4 | Update `transformers`, then make the scan fail | `uv.lock`, `image-scan.yml`, `README.md` |

Step 1 comes first because it protects the others. In step 4 the scan comes last: turned on
earlier, it fails for problems that steps 3 and 4 fix.

## 3. Step 1: run the tests in CI

Add this job to `.github/workflows/ci.yml`:

```yaml
  test:
    name: Tests
    runs-on: ubuntu-latest
    timeout-minutes: 15
    services:
      postgres:
        image: postgres:17
        env:
          POSTGRES_DB: rag
          POSTGRES_PASSWORD: ci-master
        ports: ["5432:5432"]
        options: >-
          --health-cmd "pg_isready -h 127.0.0.1 -U postgres -d rag"
          --health-interval 2s --health-timeout 3s --health-retries 30
      redis:
        image: redis:7.4-alpine
        ports: ["6379:6379"]
        options: >-
          --health-cmd "redis-cli ping"
          --health-interval 2s --health-timeout 3s --health-retries 30
    env:
      # Set, so an unreachable service fails the tests instead of skipping them
      DATABASE_TEST_URL: postgresql://postgres:ci-master@127.0.0.1:5432/postgres
      REDIS_TEST_URL: redis://127.0.0.1:6379/15
    steps:
      - uses: actions/checkout@v7
      - uses: actions/setup-python@v7
        with:
          python-version-file: .python-version
      - name: Install the versions in uv.lock, with CPU-only torch
        run: |
          pip install uv==0.13.7
          uv export --locked --extra dev --extra ui --no-emit-project --no-hashes -o locked.txt
          uv pip install --system --torch-backend cpu -c locked.txt -e ".[dev,ui]"
      - name: Create the database users
        env:
          POSTGRES_ID: ${{ job.services.postgres.id }}
          RAG_OWNER_PASSWORD: ci-owner
          RAG_ADMIN_PASSWORD: ci-admin
          RAG_CHAT_PASSWORD: ci-chat
        run: |
          docker exec -i -e RAG_OWNER_PASSWORD -e RAG_ADMIN_PASSWORD -e RAG_CHAT_PASSWORD \
            "$POSTGRES_ID" psql -q -U postgres -d rag -f - < deploy/create-db-users.sql
      - run: pytest -rs
```

- The passwords are not secrets: they belong to a database that lives for one job.
- The release needs no change. It already runs `ci.yml` and publishes nothing until it passes.
- No models are downloaded: the tests use the stand-ins in `tests/fakes.py`.

Correct the places that say CI runs no tests:

- [x] `README.md`: the sentence after the development commands, the CI section (diagram, "All
      four jobs", table, "No Python tests"), the Releases section, and the limits list near the end
- [x] `AGENTS.md`: the line under Commands (local file, not in git)

**Done when**

- [ ] The Tests job is green, with 0 skipped
- [ ] On a throwaway branch, a deliberately broken permission check turns it red

## 4. Step 2: pin the actions

Replace every tag with the commit it points to, and keep the version as a comment. These are
the versions the tags mean today, so nothing changes in behaviour.

| Action | Pin |
|---|---|
| `actions/checkout` | `3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1` |
| `actions/setup-python` | `6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0` |
| `hashicorp/setup-terraform` | `dfe3c3f87815947d99a8997f908cb6525fc44e9e # v4.0.1` |
| `docker/setup-buildx-action` | `f87e5991a6d7451dcb8d9637bfbc97413f497069 # v4.4.1` |
| `docker/build-push-action` | `c3c9e263c25d99ce0380d002d59b67737d91b0dc # v7.4.0` |
| `docker/login-action` | `8aa5831fb8d48d8f76594c7ddde61ae58019f550 # v4.8.0` |
| `aws-actions/configure-aws-credentials` | `61815dcd50bd041e203e49132bacad1fd04d2708 # v5.1.1` |
| `aquasecurity/trivy-action` | `ed142fd0673e97e23eac54620cfb913e5ce36c25 # v0.36.0` |

- `trivy-action` is pinned today by the ID of the signed tag, not of the commit. Both lead to
  the same code; the commit ID is the usual form.
- `configure-aws-credentials` stays on v5. v6 exists, but the deploy login has never run:
  change one thing at a time, in M7.

Pins get old, so let Dependabot propose new ones. Create `.github/dependabot.yml`:

```yaml
version: 2
updates:
  - package-ecosystem: github-actions
    directory: /
    schedule:
      interval: weekly
    cooldown:
      default-days: 7 # a hijacked release is usually found within days
    groups:
      actions:
        patterns: ["*"]
  - package-ecosystem: uv
    directory: /
    schedule:
      interval: weekly
    open-pull-requests-limit: 0 # security fixes only
```

Dependabot alerts were off for this repo. Both settings were turned on 2026-12-30 with:

```powershell
gh api -X PUT repos/khanhdoan-2809/local-agentic-rag/vulnerability-alerts
```

```powershell
gh api -X PUT repos/khanhdoan-2809/local-agentic-rag/automated-security-fixes
```

**Done when**

- [x] `git grep -nE "uses: [^.].*@v" .github` finds nothing
- [ ] `actionlint` passes and CI is green
- [x] The repo's **Security** tab shows Dependabot alerts as on

## 5. Step 3: lock the UI packages

1. Rename `ui/requirements.txt` to `ui/requirements.in`. It keeps the two ranges you edit by hand.
2. Generate the new `ui/requirements.txt`: 34 packages with exact versions and hashes, using
   the same versions as `uv.lock`.

   ```powershell
   uv export --locked --extra dev --extra ui --no-emit-project --no-hashes -q -o $env:TEMP\locked.txt
   ```

   ```powershell
   uv pip compile ui/requirements.in -c $env:TEMP\locked.txt --python-version 3.11 --python-platform x86_64-manylinux_2_28 --generate-hashes --no-header --no-annotate -q -o ui/requirements.txt
   ```

3. In `ui/Dockerfile`, accept only those files, and remove two build tools that the app doesn't
   need. The two HIGH findings in the UI image come from copies inside `setuptools`.

   ```dockerfile
   RUN pip install --no-cache-dir --require-hashes -r requirements.txt \
    && pip uninstall -y setuptools wheel
   ```

4. In the lint job of `ci.yml`, after the install step, check that the two lock files agree:

   ```yaml
      - name: ui/requirements.txt matches uv.lock
        run: |
          uv pip compile ui/requirements.in -c locked.txt --python-version 3.11 \
            --python-platform x86_64-manylinux_2_28 --generate-hashes --no-header --no-annotate \
            -q -o ui/requirements.txt
          git diff --exit-code ui/requirements.txt
   ```

Add the two commands to the README, next to "To upgrade a dependency".

**Done when**

- [ ] `docker compose up -d --build ui` starts, and you can log in and ask a question
- [ ] CI is green, and turns red when only one of the two lock files changes

## 6. Step 4: update `transformers`, then make the scan fail

`transformers` runs the embedding model and the reranker, so an update can move search results
even when all tests pass: the tests use fake models. Measure before and after.

**Turn the embedding cache off for both runs.** `tools/evaluate.py` uses the app's Redis cache,
which keeps vectors for 7 days under the model's *name*. With it on, the second run would read
the old version's vectors and always look fine.

1. Measure with the old version. The index on disk must be up to date.

   ```powershell
   $env:EMBEDDING_CACHE_TTL_SECONDS = "0"
   ```

   ```powershell
   uv run --no-sync python tools/evaluate.py --save data/evaluation/runs/before-transformers.json
   ```

2. Update. This changes 5.24.1 to 5.27.1 and adds two packages, `tomlkit` and `kernels`. Every
   version with the fix adds them, so 5.25 is no smaller a step.

   ```powershell
   uv lock --upgrade-package transformers
   ```

   ```powershell
   uv sync --extra dev --extra ui
   ```

3. Measure again, in the same terminal:

   ```powershell
   uv run --no-sync python tools/evaluate.py --compare data/evaluation/runs/before-transformers.json
   ```

   | Result | Then |
   |---|---|
   | Nothing changed | Keep the index and the caches |
   | Something changed | Raise `ANSWER_CACHE_VERSION` and `EMBEDDING_CACHE_VERSION` in `cache/versions.py`, ingest everything into a new `CHROMA_COLLECTION`, and compare again. If it is still worse, stay on 5.24.1: the app doesn't use the vulnerable part |

4. Rebuild with `docker compose up -d --build`. A worker that keeps running still has the old version.
5. In `image-scan.yml`, set `exit-code: "1"`, and update the README's paragraph about the scan.
   GitHub then emails you when a Monday scan fails. To accept a finding, add its ID to
   `.trivyignore` with the reason.

**Done when**

- [x] The comparison shows no lost passage
- [ ] `pytest` passes, and a chat in the browser answers with sources
- [ ] **Actions → Image scan → Run workflow** is green for both images with `exit-code: "1"`

`chromadb` and `orjson` also have critical warnings, with no fixed version yet. They affect
Chroma's server and HTTP client, which the app doesn't use. The scan doesn't show them, because
`ignore-unfixed` is on. Dependabot alerts will: dismiss them there with this reason.

## 7. How this breaks

| Problem | What you see | What to do |
|---|---|---|
| A test depends on timing | The Tests job fails now and then | Fix that test. Don't add automatic retries: they also hide real races |
| Dependabot updates a package the UI uses | Its pull request fails at "matches uv.lock" | Run the two commands from step 3 on that branch |
| Your `uv` writes the file differently from CI's | The same check fails, but versions are equal | Generate it with `uvx uv@0.13.7 pip compile ...` |
| A fix comes out on a Sunday | Monday's scan is red | That is its job. It doesn't block pull requests or releases |
| A scan on your PC finds more than GitHub's | Debian packages such as `openssl` | Your copy of `python:3.11-slim` is old: run `docker pull python:3.11-slim` and build again. GitHub always downloads the current one |
| Tests pass, but search got worse | Nothing in CI | Only `tools/evaluate.py` shows it. Run it after any model library update |

## 8. Not in this plan

- **Tag and branch rules, and a manual approval before a deploy.** The next step for the release
  path: a `v*` tag still runs commands as root on the server. The approval changes the AWS login
  rule in `infra/github_oidc.tf`, so it belongs to M7.
- **Base images by digest** (`python:3.11-slim@sha256:...`). Worth it once Dependabot's pull
  requests are routine: a pinned base gets no system fixes until you merge one.
- **Hashes for the API image.** Its Dockerfile removes torch from the list line by line, which
  breaks when each package has hash lines under it.
- **Fixed revisions of the Hugging Face models.** The same idea as step 2, for model files.
- **Login protection** (M5), and the other findings of the security test.

## 9. Results (2026-12-30)

The `run:` steps of `ci.yml` were run in Linux containers, on a clean copy of the last commit plus
these changes. That is close to GitHub's servers, but not the same.

| Check | Result |
|---|---|
| Tests job | 503 passed, 0 skipped, in 1 min 57 s |
| Tests with the permission check switched off | Fail, as they should (`202 == 403`) |
| Lint job | `ruff` and `pyright` pass |
| "matches uv.lock" | Passes; fails when only `ui/requirements.txt` or only `uv.lock` changes |
| `transformers` 5.24.1 → 5.27.1 | All 33 questions give the same results. For 12 questions, the vectors and reranker scores were compared too: identical. So the index and the cache versions stay |
| Image scan with `exit-code: "1"` | Green for both images, on the current `python:3.11-slim` |
| New images | Login and one real chat (`qwen2.5:7b`) gave an answer with sources; the UI answers its health check |

Not tested: the jobs on GitHub itself, a Dependabot pull request, and the UI in a browser.
