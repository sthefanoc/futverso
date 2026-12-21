# Development progress

Last updated: 2026-12-21 (task 01.2).

## Status legend

| Status | Meaning |
|---|---|
| Planned | Scoped, not started. |
| In Progress | Being implemented on a branch. |
| In Review | Pull request open, awaiting owner review. |
| Changes Requested | Review asked for changes. |
| Blocked | Waiting on a decision or external dependency. |
| Merged | Pull request merged into `staging`. |
| Completed | Stage closed: all tasks merged and acceptance criteria verified. |

## Stages

| Stage | Product delivered | Depends on | Status |
|---|---|---|---|
| 01 | Runnable setup, CI and documentation | — | In Progress |
| 02 | Domain model and regulations | 01 | Planned |
| 03 | Historical ingestion, updates and reconciliation | 02 | Planned |
| 04 | Standings API and snapshots | 03 | Planned |
| 05 | Public comparator | 04 | Planned |
| 06 | Deterministic simulator | 04, 05 | Planned |
| 07 | Models, backtests and Monte Carlo | 03, 06 | Planned |
| 08 | Accounts, predictions and survival games | 03, 04 (independent of 07) | Planned |
| 09 | Traceable AI queries | 05, 07 (predictions optional) | Planned |
| 10 | Original classic fantasy | 08, authorized individual coverage | Planned |

Source: [00-architecture.md §8](00-architecture.md).

## Stage 01 tasks

| Task | Scope | Depends on | Status | PR |
|---|---|---|---|---|
| 01.1 | Backend API foundation (`apps/api`): settings, logging, request IDs, Problem Details, async DB session, health/version, async Alembic baseline, OpenAPI export, Makefile, ADR-001/002/003/011/013 | — | Merged (2026-12-21, merge commit `081f845`) | [#3](https://github.com/sthefanoc/futverso/pull/3) |
| 01.2 | API CI (lock check, lint, types, unit, PostgreSQL 17 integration, migrations zero→head, OpenAPI check, secrets scan, dependency audit) and Dependabot, ADR-014 | 01.1 | In Review (CI runs blocked by account billing) | [#4](https://github.com/sthefanoc/futverso/pull/4) |
| 01.3 | Dockerfile, Docker Compose (api, postgres, redis, one-shot migration), Makefile `dev`/`down` | 01.1 | Planned | — |
| 01.4 | Next.js web app and generated TypeScript client in `packages/api-client`, ADR-004 | 01.1, 01.3 | Planned | — |
| 01.5 | Celery worker/beat profile, compose smoke test, ADR-005, Stage 01 closure | 01.3 | Planned | — |

## Pull request log

| PR | Title | Target | Status |
|---|---|---|---|
| [#1](https://github.com/sthefanoc/futverso/pull/1) | Project specifications (docs) | `staging` | Merged |
| [#2](https://github.com/sthefanoc/futverso/pull/2) | `staging` → `production` | `production` | Open |
| [#3](https://github.com/sthefanoc/futverso/pull/3) | Feat add fastapi api foundation | `staging` | Merged |
| [#4](https://github.com/sthefanoc/futverso/pull/4) | Ci add api ci pipeline and dependabot | `staging` | In Review |

## Validation results (task 01.1)

Run locally on 2026-12-20 with Python 3.13.18, uv 0.11.32 and PostgreSQL 16.15.

| Check | Command | Result |
|---|---|---|
| Lockfile | `cd apps/api && uv lock --check` | Pass |
| Install | `make setup` | Pass |
| Lint and types | `make lint` | Pass (Ruff clean, Pyright 0 errors) |
| Unit + API tests | `make test` | 101 passed, 10 deselected |
| Integration tests | `FUTVERSO_REQUIRE_DB=1 make test-integration` | 10 passed |
| All tests + coverage | `make test-all` | 111 passed, 97.35% coverage |
| OpenAPI sync | `make openapi-check` | Pass |
| Migrations | `make migrate` on an empty database | Pass (baseline applied) |
| Manual smoke | `make dev-api` + curl | Pass (output in PR #3) |

## Validation results (task 01.2)

### Local

Run on 2026-12-21 with Python 3.13.18, uv 0.11.32, `UV_LOCKED=1`, on a freshly created
UTF-8 PostgreSQL 16.15 cluster on `127.0.0.1` (no PostgreSQL 17 or Docker in the sandbox).

| Check | Command | Result |
|---|---|---|
| Lockfile | `make lock-check` | Pass |
| Install | `make setup` | Pass |
| Lint and types | `make lint` | Pass (Ruff clean, 37 files formatted, Pyright 0 errors) |
| Unit + API tests | `make test` | 101 passed, 10 deselected |
| OpenAPI sync | `make openapi-check` | Pass (up to date) |
| Migrations | `make migrate` on an empty database | Pass (baseline applied) |
| Model/schema drift | `make migrate-check` | Pass (no new upgrade operations) |
| Integration tests | `FUTVERSO_REQUIRE_DB=1 make test-integration` | 10 passed, 0 skipped |
| All tests + coverage | `FUTVERSO_REQUIRE_DB=1 make test-all` | 111 passed, 97.35% coverage |
| Secrets scan | `make secrets-scan` (gitleaks 8.30.1, checksum-verified) | No leaks; full history (34 commits scanned) in about 0.2 s; no allowlist needed |
| Dependency audit | `make audit` | Not runnable here: the sandbox proxy blocks `api.osv.dev` (exit 2, which also proves an outage fails the target). Behavior verified against a local mock OSV server: exit 0 when clean, exit 1 on findings, 46 packages audited including dev (29 with `--no-dev`). |
| Workflow lint | `actionlint` 1.7.12 with shellcheck 0.12.0 | 0 findings |
| Workflow security | `zizmor --offline` 1.33.1 (regular and pedantic personas) | 0 findings; `unpinned-images` on `postgres:17` ignored inline with justification |
| Dependabot schema | `check-jsonschema --builtin-schema vendor.dependabot` 0.40.0 | Pass |
| Negative: stale OpenAPI | changed a route summary, `make openapi-check` | Failed as expected (reverted) |
| Negative: model drift | added a scratch table to `Base.metadata`, `make migrate-check` | Failed as expected with `add_table` (reverted) |
| Negative: planted secret | `gitleaks dir` on a temporary file with a fake AWS key | 2 leaks detected, exit 1 (file deleted) |

### GitHub Actions

| Run | Head | Result |
|---|---|---|
| [50700688716](https://github.com/sthefanoc/futverso/actions/runs/50700688716) (attempts 1 and 2) | `5b22dd5` | Not started. Every job failed after about 2 s with no steps: "The job was not started because recent account payments have failed or your spending limit needs to be increased." `ci-ok` also failed (no false green). |
| [50701169805](https://github.com/sthefanoc/futverso/actions/runs/50701169805) | `a11946d` | Not started (same billing annotation). |
| [50701279389](https://github.com/sthefanoc/futverso/actions/runs/50701279389) | `87ea10b` | Not started (same billing annotation). |

PostgreSQL 17 version, CI Python patch version and CI test counts are pending a run that
starts; they will be recorded here and in ADR-011.

## Pending decisions

Copied from [00-architecture.md §9](00-architecture.md): name/domain/brand; repository and
path; code license; monthly budget and hosting provider; data licenses and coverage;
official annual rules; LGPD policy and email; LLM provider (Stage 09 only); fantasy weights
and economy (Stage 10).

## Technical debt and risks

| Item | Notes |
|---|---|
| PostgreSQL 16 vs 17 | Locally validated on PostgreSQL 16.15 only. The CI integration job (01.2) runs on `postgres:17` and fails unless the server is 17+ and UTF-8, but no run has started yet (account billing). Compose verification is pending in 01.3. |
| Actions billing and minutes | The repository is private on a Free personal account (2,000 included minutes per month). CI runs are currently refused by GitHub because of a failed payment or spending limit; the owner must fix this in Billing & plans. Each run uses five jobs; billed minutes are rounded up per job. The owner approved making the repository public once the secrets scan is clean (it is: no leaks over the full history); standard GitHub-hosted runners are free for public repositories, so this item becomes moot then. |
| Dependabot activation | The default branch is now `staging`, so Dependabot starts once PR #4 merges there. Its first PRs will also exercise the CI without secrets. |
| Branch protection and CodeQL | Not available for private repositories on the Free plan. Both become options once the repository is public (out of scope for 01.2); `ci-ok` is the single check to require. |
| `uv audit` is a preview command | Output and flags may change with a uv upgrade; uv is pinned, so re-check `make audit` when bumping uv. Requires `api.osv.dev`. |
| Database encoding | `SQL_ASCII` clusters break the psycopg 3 dialect (text returned as bytes). Compose (01.3) must use UTF-8 (the official image default). |
| Docs layout | Specs live at `docs/NN-*.md`, while 00 §4 shows `docs/{adr,architecture,stages,blog}/`. Moving specs into `docs/stages/` is deferred. |
| Problem `type` | All problems use `about:blank` until a public domain/URI scheme for problem types is decided. |
| pytest-socket | Enabled (`--disable-socket`, loopback hosts only). A non-loopback `TEST_DATABASE_URL` host (for example a Compose service name) will be blocked; 01.3 must allow it explicitly. |
| Reloader output | With `--reload`, uvicorn's supervisor prints a few plain-text startup lines before the app configures JSON logging. Production runs without `--reload`. |
| PostgreSQL error text | `hide_parameters=True` hides bound values, but some server messages quote input (e.g. `invalid input syntax for type integer: "..."`) and reach logged tracebacks. Consider scrubbing exception text or validating input before it reaches SQL. |
| hatchling | The build backend is not pinned by `uv.lock` (uv does not lock build requirements). Accepted for now: the package is only installed editable from source; pin it if builds ever drift or when 01.3 builds images. |
| HTTP client in lifespan | 01-setup step 2 mentions an HTTP client in the lifespan; none is created until a feature needs one. |

## Next recommended task

First, the owner resolves the Actions billing block so PR #4's CI can run on PostgreSQL 17.
Then 01.3: Dockerfile and Docker Compose (api, postgres 17, redis, one-shot migration),
Makefile `dev`/`down`.
