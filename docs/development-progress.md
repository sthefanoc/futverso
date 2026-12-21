# Development progress

Last updated: 2026-12-20 (task 01.1).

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
| 01.1 | Backend API foundation (`apps/api`): settings, logging, request IDs, Problem Details, async DB session, health/version, async Alembic baseline, OpenAPI export, Makefile, ADR-001/002/003/011/013 | — | In Review | [#3](https://github.com/sthefanoc/futverso/pull/3) |
| 01.2 | API CI (lock check, lint, types, unit, PostgreSQL 17 integration, migrations zero→head, OpenAPI check) and Dependabot | 01.1 | Planned | — |
| 01.3 | Dockerfile, Docker Compose (api, postgres, redis, one-shot migration), Makefile `dev`/`down` | 01.1 | Planned | — |
| 01.4 | Next.js web app and generated TypeScript client in `packages/api-client`, ADR-004 | 01.1, 01.3 | Planned | — |
| 01.5 | Celery worker/beat profile, compose smoke test, ADR-005, Stage 01 closure | 01.3 | Planned | — |

## Pull request log

| PR | Title | Target | Status |
|---|---|---|---|
| [#1](https://github.com/sthefanoc/futverso/pull/1) | Project specifications (docs) | `staging` | Merged |
| [#2](https://github.com/sthefanoc/futverso/pull/2) | `staging` → `production` | `production` | Open |
| [#3](https://github.com/sthefanoc/futverso/pull/3) | Feat add fastapi api foundation | `staging` | In Review |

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

## Pending decisions

Copied from [00-architecture.md §9](00-architecture.md): name/domain/brand; repository and
path; code license; monthly budget and hosting provider; data licenses and coverage;
official annual rules; LGPD policy and email; LLM provider (Stage 09 only); fantasy weights
and economy (Stage 10).

## Technical debt and risks

| Item | Notes |
|---|---|
| PostgreSQL 16 vs 17 | 01.1 was validated on PostgreSQL 16.15 (no Docker in the sandbox). Target is 17; verify in CI (01.2) and Compose (01.3). |
| Database encoding | `SQL_ASCII` clusters break the psycopg 3 dialect (text returned as bytes). Compose (01.3) must use UTF-8 (the official image default). |
| Docs layout | Specs live at `docs/NN-*.md`, while 00 §4 shows `docs/{adr,architecture,stages,blog}/`. Moving specs into `docs/stages/` is deferred. |
| Problem `type` | All problems use `about:blank` until a public domain/URI scheme for problem types is decided. |
| pytest-socket | Enabled (`--disable-socket`, loopback hosts only). A non-loopback `TEST_DATABASE_URL` host (for example a Compose service name) will be blocked; 01.3 must allow it explicitly. |
| Reloader output | With `--reload`, uvicorn's supervisor prints a few plain-text startup lines before the app configures JSON logging. Production runs without `--reload`. |
| PostgreSQL error text | `hide_parameters=True` hides bound values, but some server messages quote input (e.g. `invalid input syntax for type integer: "..."`) and reach logged tracebacks. Consider scrubbing exception text or validating input before it reaches SQL. |
| hatchling | The build backend is not pinned by `uv.lock`. |
| HTTP client in lifespan | 01-setup step 2 mentions an HTTP client in the lifespan; none is created until a feature needs one. |

## Next recommended task

01.2: GitHub Actions for the API (lock check, lint/types, unit/API tests, PostgreSQL 17
integration tests with `FUTVERSO_REQUIRE_DB=1`, migration round trip, `make openapi-check`)
plus Dependabot for uv and GitHub Actions.
