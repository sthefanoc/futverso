# Development progress

Last updated: 2026-12-23 (task 01.5a).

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
| 01 | Runnable setup, CI and documentation | — | In Progress (closes with 01.5b) |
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
| 01.2 | API CI (lock check, lint, types, unit, PostgreSQL 17 integration, migrations zero→head, OpenAPI check, secrets scan, dependency audit) and Dependabot, ADR-014 | 01.1 | Merged (2026-12-21, merge commit `ce5203e`; CI verified by [run 50702958575](https://github.com/sthefanoc/futverso/actions/runs/50702958575)) | [#4](https://github.com/sthefanoc/futverso/pull/4) |
| 01.3 | API Dockerfile, Docker Compose (api, postgres 17, redis 8, one-shot migration), Makefile `dev`/`down`/`build`/`logs`/`ps`/`dev-migrate`/`clean-volumes`/`seed-demo`, CI `container` job, ADR-015 | 01.1 | Merged (2026-12-21, merge commit `6c7fd9e`; CI [run 50706248421](https://github.com/sthefanoc/futverso/actions/runs/50706248421)) | [#5](https://github.com/sthefanoc/futverso/pull/5) |
| 01.4a | pnpm workspace (Node 26, pnpm 12.30.1), generated TypeScript client in `packages/api-client`, Next.js web app in `apps/web` with an API status page and a same-origin API proxy, Vitest and Playwright/axe tests, `-web` Make targets, CI `web` and `web-e2e` jobs, Dependabot npm, ADR-004 | 01.1, 01.3 | Merged (2026-12-21, merge commit `8423ef9`; staging CI [run 50851836017](https://github.com/sthefanoc/futverso/actions/runs/50851836017)) | [#7](https://github.com/sthefanoc/futverso/pull/7) |
| 01.4b | Web container image (standalone output, non-root) and `web` service in Compose, CI `web-container` job (build and standalone smoke test), Dependabot for the web base image | 01.4a | Merged (2026-12-23, merge commit `01f67d1`; staging CI [run 51223705931](https://github.com/sthefanoc/futverso/actions/runs/51223705931)) | [#9](https://github.com/sthefanoc/futverso/pull/9) |
| 01.5a | Celery 5.7 worker and beat (Redis broker, JSON only, at-least-once, single beat with a heartbeat), `futverso.system.ping` smoke task and `worker_smoke` CLI, Compose profile `workers`, Make `dev-workers`/`worker-smoke`/`dev-worker`, Redis service in the CI `integration` job, ADR-005 | 01.3 | In Review | [#12](https://github.com/sthefanoc/futverso/pull/12) |
| 01.5b | CI `compose-smoke` job (full `docker compose up` with workers), README clean-clone pass, Stage 01 acceptance checklist and closure | 01.5a | Planned | — |

## Pull request log

| PR | Title | Target | Status |
|---|---|---|---|
| [#1](https://github.com/sthefanoc/futverso/pull/1) | Project specifications (docs) | `staging` | Merged |
| [#2](https://github.com/sthefanoc/futverso/pull/2) | `staging` → `production` (specs and 01.1) | `production` | Merged (2026-12-21; `production` at `bf85b6e`) |
| [#3](https://github.com/sthefanoc/futverso/pull/3) | Feat add fastapi api foundation | `staging` | Merged |
| [#4](https://github.com/sthefanoc/futverso/pull/4) | Ci add api ci pipeline and dependabot | `staging` | Merged |
| [#5](https://github.com/sthefanoc/futverso/pull/5) | Feat add docker compose local stack | `staging` | Merged |
| [#6](https://github.com/sthefanoc/futverso/pull/6) | Build: bump astral-sh/uv from 0.11.32 to 0.14.0 in /apps/api (Dependabot) | `staging` | Open |
| [#7](https://github.com/sthefanoc/futverso/pull/7) | Feat add nextjs web foundation | `staging` | Merged |
| [#8](https://github.com/sthefanoc/futverso/pull/8) | Build(deps-dev): bump @types/react (Dependabot) | `staging` | Closed (superseded by #11) |
| [#9](https://github.com/sthefanoc/futverso/pull/9) | Feat add web container and compose service | `staging` | Merged (2026-12-23) |
| [#10](https://github.com/sthefanoc/futverso/pull/10) | Build promote stage 01 tasks 01.2 to 01.4b to production | `production` | Open |
| [#11](https://github.com/sthefanoc/futverso/pull/11) | Build(deps): web-minor-patch group (Dependabot) | `staging` | Open |
| [#12](https://github.com/sthefanoc/futverso/pull/12) | Feat add celery worker and beat profile | `staging` | In Review |
| [#14](https://github.com/sthefanoc/futverso/pull/14) | Ci bump uv to 0.14.0 in the api pipeline | `staging` | In Review |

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
| [50700688716](https://github.com/sthefanoc/futverso/actions/runs/50700688716) (attempts 1 and 2), [50701169805](https://github.com/sthefanoc/futverso/actions/runs/50701169805), [50701279389](https://github.com/sthefanoc/futverso/actions/runs/50701279389), [50701448454](https://github.com/sthefanoc/futverso/actions/runs/50701448454) | PR #4 heads | Not started while the repository was private: "recent account payments have failed or your spending limit needs to be increased". `ci-ok` failed too (no false green). History only. |
| [50702770823](https://github.com/sthefanoc/futverso/actions/runs/50702770823) | `ce5203e` (push to `staging`) | Not started (same billing block, before the repository became public). |
| [50702958575](https://github.com/sthefanoc/futverso/actions/runs/50702958575) | `ce5203e` (`workflow_dispatch` on `staging`) | **Success** after the repository became public: `quality` 17 s, `unit` 20 s, `integration` 36 s, `secrets` 10 s, `ci-ok` 3 s. |

Results of run 50702958575 (from the job annotations):

| Item | Value |
|---|---|
| PostgreSQL | 17.12 (Debian 17.12-1.pgdg13+1), `server_version_num=170012`, encoding `UTF8` |
| Python / uv | 3.13.14 / 0.11.32 (`ubuntu-24.04`) |
| Unit + API tests | 101 passed, 10 deselected |
| Integration tests | 10 passed, 0 skipped |
| All tests + coverage | 111 passed, 97.35% coverage |
| Dependency audit, secrets scan, lint, OpenAPI check | Pass |

## Validation results (task 01.3)

Run locally on 2026-12-21 with Docker Engine 29.9.3, Docker Compose v5.7.1, Python 3.13.18
and uv 0.11.32. The sandbox cannot download blobs from `ghcr.io` and intercepts TLS, so the
local image builds used a sandbox-only Compose override (not committed) that substituted an
equivalent uv 0.11.32 binary for the `ghcr.io/astral-sh/uv` stage and passed the proxy CA
as the `build_ca` secret. The GitHub `container` job builds the committed Dockerfile as is.
The rows below were run on the branch before commit `ef2348e` and the independent-review
fixes; after those, `make dev` and `make dev-migrate` were re-run from a state without the
API image (both pass; the image is now built once, by the `api` service).

| Check | Command | Result |
|---|---|---|
| Lockfile / install | `make lock-check`, `make setup` | Pass |
| Lint and types | `make lint` | Pass (Ruff clean, Pyright 0 errors) |
| Unit + API tests | `make test` | 103 passed, 10 deselected (2 new exporter tests) |
| OpenAPI sync | `make openapi-check` | Pass (byte-identical) |
| Secrets scan | `make secrets-scan` (gitleaks 8.30.1) | No leaks |
| Dependency audit | `make audit` | Not runnable here (`api.osv.dev` blocked by the sandbox proxy); covered by CI |
| Dockerfile lint | hadolint v2.14.0 (`--failure-threshold warning`) | 0 findings |
| Workflow lint / security | actionlint 1.7.12 with shellcheck 0.11.0; zizmor 1.33.1 `--offline` (regular and pedantic) | 0 findings (1 existing inline ignore) |
| Dependabot schema | `check-jsonschema --builtin-schema vendor.dependabot` 0.40.0 | Pass (`docker` and `docker-compose` accepted) |
| Compose config | `docker compose config --quiet`, with and without `.env` | Pass |
| Stack start | `cp .env.example .env && make dev` (no project image, warm build cache) | Exit 0 in 15 s; api, postgres, redis healthy; migrate exited 0 |
| Endpoints | curl `/health/live`, `/health/ready`, `/api/v1/version` | 200 ok, 200 ready, `commit` equal to `git rev-parse HEAD` |
| Migrations | `select version_num from alembic_version` | `068eed79570d` (baseline, head) |
| PostgreSQL | `select version(), current_setting('server_encoding')` | PostgreSQL 17.12 (Debian 17.12-1.pgdg13+1), UTF8 |
| Persistence | sentinel row, `make down`, `make dev` | Row still present (table dropped afterwards) |
| Readiness without DB | `docker compose stop postgres` | `/health/ready` 503 `not_ready` in 0.015 s; `/health/live` 200; back to 200 after `start` |
| Non-root | `docker compose exec api id` | `uid=10001(futverso) gid=10001(futverso)` |
| Image | `docker image ls`, `docker history --no-trunc` | 298 MB in the local containerd store (206 MB on the CI runner); no password, proxy, secret or certificate strings in the history |
| Exporter in image | `python -m futverso.cli.openapi export` | Exit 2: "pass --output (not running from a source checkout)" |
| Host tests on Compose PostgreSQL 17 | `make migrate-check`; `FUTVERSO_REQUIRE_DB=1 make test-integration`; `FUTVERSO_REQUIRE_DB=1 make test-all` | No new upgrade operations; 10 passed, 0 skipped; 113 passed, 97.40% coverage |
| Migration failure | `migrate` with a wrong password | Exit 1, `password authentication failed`; password not in the output |
| Destructive target guard | `make clean-volumes` without `CONFIRM=yes` | Refused, exit 1 |
| Demo seed | `make seed-demo` | Prints the placeholder message |
| GitHub Actions | [run 50705470778](https://github.com/sthefanoc/futverso/actions/runs/50705470778) on PR #5 (`67b68db`, after the independent-review fixes) | All six jobs success: `quality`, `unit`, `integration` (PostgreSQL 17.12, 113 passed, 97.40%), `secrets`, `container` (`uid=10001, size=206 MB`), `ci-ok` |

## Validation results (task 01.4a)

Run locally on 2026-12-21 with Node 26.15.1, pnpm 12.30.1 and Chromium from the sandbox
(`PW_CHROMIUM_EXECUTABLE`; Playwright 1.66.0).

| Check | Command | Result |
|---|---|---|
| Install | `make setup-web` | Pass (frozen lockfile; no dependency build scripts pending) |
| Client drift | `make client-check` | Pass (up to date) |
| Lint, format, types | `make lint-web` | Pass (ESLint 0 errors / 0 warnings, Prettier clean, `tsc` clean in both packages) |
| Unit tests | `make test-web` | api-client 11 passed; web 67 passed (4 files) |
| Coverage (web, `lib/` + `features/`) | `make test-web` | 100% lines, 98.33% branches (threshold 80%) |
| Build | `make build-web` | Pass (Next.js 16.5.1, Turbopack): `○ /`, `○ /_not-found`, `ƒ /api/[...path]` |
| End-to-end | `make e2e-web` (no retries) | 18 passed (9 tests × desktop and mobile) in 6.4 s; axe: 0 violations |
| Audit | `make audit-web` | No known vulnerabilities (runtime and dev) |
| Workflow lint / security | actionlint with shellcheck; zizmor 1.33.1 `--offline` (regular and pedantic) | 0 findings (1 existing inline ignore) |
| Dependabot schema | `check-jsonschema --builtin-schema vendor.dependabot` 0.40.0 | Pass |
| API regression | `make setup-api lint-api test-api openapi-check` | Pass: Pyright 0 errors, 103 passed / 10 deselected, OpenAPI up to date |

Manual check against the real stack (`make dev` with the sandbox-only override from 01.3,
then `make build-web start-web`):

| Check | Result |
|---|---|
| `GET /` | 200, `<html lang="pt-BR"`, status "API disponível" |
| `GET /api/health/ready` | 200 `{"status":"ready"}` with `x-request-id` and `cache-control: no-store` |
| `GET /api/v1/version` | 200, `commit` equal to the branch HEAD |
| `docker compose stop postgres` | `/api/health/ready` 503 `not_ready`; UI "API no ar, mas o banco de dados não respondeu"; after `start` and "Tentar novamente": "API disponível" |
| `docker compose stop api` | `/api/health/ready` 502 `UPSTREAM_UNAVAILABLE` Problem Details; UI "Não foi possível contatar a API" with the reference code; after `start` and retry: "API disponível" |
| `curl -I /` | CSP, `nosniff`, `Referrer-Policy`, `X-Frame-Options: DENY`, `Permissions-Policy`; no `X-Powered-By` |
| `POST /api/health/ready` | 405 `METHOD_NOT_ALLOWED` Problem Details |
| `GET /api/v1/%2e%2e/x` | 404 `NOT_FOUND` Problem Details |
| Rewrites experiment | A temporary `rewrites()` built with `API_INTERNAL_URL=…:8000` and started with `…:18099` still proxied to `:8000`; `routes-manifest.json` contained the build-time address. Not committed; motivates the Route Handler. |

GitHub Actions: [run 50806624397](https://github.com/sthefanoc/futverso/actions/runs/50806624397)
on PR #7 (`9733962`, after the independent-review fixes): all eight jobs succeeded:
`quality` 17 s, `unit` 16 s, `integration` 40 s, `secrets` 5 s, `container` 20 s, `web`
41 s, `web-e2e` 55 s, `ci-ok` 3 s. Annotations: Node 26.13.1, pnpm 12.30.1, Next.js 16.5.1,
TypeScript 5.9.3; web unit tests 11 + 67 passed, 100% lines; Playwright 18 passed with no
retries. Earlier green run before those fixes:
[50804811753](https://github.com/sthefanoc/futverso/actions/runs/50804811753) (`c33d0c2`).

## Validation results (task 01.4b)

Run locally on 2026-12-21 with Docker Engine 29.9.3, Docker Compose v5.7.1, Node 26.15.1
and pnpm 12.30.1. As in 01.3, the sandbox intercepts TLS and cannot download `ghcr.io`
blobs, so Compose used a sandbox-only override (not committed) that passes the proxy CA as
the `build_ca` secret to both builds and substitutes an equivalent uv 0.11.32 binary for
the API's `ghcr.io/astral-sh/uv` stage. The web Dockerfile itself needed no substitution.

| Check | Command | Result |
|---|---|---|
| Build with standalone output | `make build-web` | Pass: `○ /`, `○ /_not-found`, `ƒ /api/[...path]`; `.next/standalone/apps/web/server.js` emitted |
| Host server on a standalone build | `next start` (port 3311, API unreachable) | Warning `"next start" does not work with "output: standalone"`, then `/` 200, a `/_next/static` chunk 200, `/api/health/ready` 502 `UPSTREAM_UNAVAILABLE` |
| Dockerfile lint | hadolint v2.14.0 (`--failure-threshold warning`) on `apps/web/Dockerfile` | 0 findings |
| Cold image build | `docker build -f apps/web/Dockerfile .` (base pulled, empty pnpm store cache) | Exit 0 in 27.9 s |
| Source-only rebuild | `page.tsx` touched, `docker compose build web` | 7 s; the dependency install layer was cached (change reverted) |
| Image size | `docker image ls` | 408 MB in the local containerd store (Node base 358 MB there; `/app` 37 MB, of which `@img/sharp-libvips` 19 MB); 288 MB on the CI runner |
| Standalone container | `docker run -e API_INTERNAL_URL=http://127.0.0.1:9` | Healthy; `/` contains `lang="pt-BR"`; `/api/health/ready` 502 `application/problem+json` with the `/api` CSP and `nosniff`; `id` uid 10001; listens on `0.0.0.0:3000` |
| Missing `API_INTERNAL_URL` | container without the variable | `/api/health/ready` 500 `PROXY_MISCONFIGURED`; the log names the variable, not a value |
| Compose config | `docker compose config --quiet`, with and without `.env` | Pass |
| Stack start | `make dev` with no volumes and no web image (warm BuildKit cache) | Exit 0 in 22 s; postgres, redis, api, web healthy; migrate exited 0 |
| Composed web | curl through `127.0.0.1:3000` | `/` 200 `lang="pt-BR"`; `/api/health/ready` 200 `{"status":"ready"}`; `/api/v1/version` `commit` equal to HEAD; a `/_next/static` CSS asset 200 |
| Headers | `curl -I /` | CSP, `nosniff`, `Referrer-Policy`, `X-Frame-Options`, `Permissions-Policy`; no `X-Powered-By` |
| Runtime user and env | `docker compose exec web id -u`, `printenv` | 10001; `HOSTNAME=0.0.0.0`, `API_INTERNAL_URL=http://api:8000` |
| API down | `docker compose stop api` | `/api/health/ready` 502 `UPSTREAM_UNAVAILABLE`; `web` stays healthy; 200 again after `start` |
| Database down | `docker compose stop postgres` | `/api/health/ready` 503 `{"status":"not_ready"}`; 200 again after `start` |
| Graceful stop | `docker compose stop web` | 277 ms |
| Restart | `make down`, `make dev` | Exit 0 in 16 s; all services healthy |
| Image history | `docker history --no-trunc` | No CA bundle, proxy, password or secret strings |
| CI smoke steps | the `web-container` job's checks replayed on a local port | uid 10001, healthy, `lang="pt-BR"`, `502 application/problem+json` |
| Workflow lint / security | actionlint with shellcheck 0.11.0; zizmor 1.33.1 `--offline` | 0 findings (1 existing inline ignore) |
| Dependabot schema | `check-jsonschema --builtin-schema vendor.dependabot` 0.40.0 | Pass |
| Web regression | `make client-check lint-web test-web e2e-web` | Pass: 11 + 67 unit tests, 100% lines / 98.33% branches, 18 e2e passed (with the expected `next start` warning) |
| API regression | `make lint-api test-api openapi-check` | Pass: 103 passed, 10 deselected; OpenAPI up to date |

GitHub Actions: [run 50855199945](https://github.com/sthefanoc/futverso/actions/runs/50855199945) on PR #9 (`cdfed0d`): all nine jobs succeeded: `quality` 20 s, `unit` 15 s, `integration` 41 s, `secrets` 6 s, `container` 17 s, `web-container` 48 s (cold image build 37 s, smoke test 6 s; annotation `uid=10001, size=288 MB`), `web` 34 s, `web-e2e` 54 s, `ci-ok` 4 s.

## Validation results (task 01.5a)

Run locally on 2026-12-23 with Python 3.13.18, uv 0.11.32, Docker Engine 29.9.3 and
Docker Compose v5.7.1, Redis 8.12.2 and PostgreSQL 17.12 from Compose. Image builds used
the same sandbox-only override as 01.3/01.4b (not committed); the worker and beat reuse
the API image, so the override needed no change.

| Check | Command | Result |
|---|---|---|
| Lockfile | `make lock-check`; `uv run python -W error -c "import celery, kombu, redis"` | Pass; celery 5.7.0, kombu 5.7.0, redis-py 8.2.1, celery-types 0.26.0 |
| Lint and types | `make lint-api` | Ruff clean; Pyright 0 errors (strict `src/`, no Celery-specific ignores) |
| Unit + API tests | `make test-api` | 136 passed, 13 deselected |
| Redis round trips | `TEST_REDIS_URL=redis://127.0.0.1:6379/15 pytest tests/integration/test_worker_redis.py`, three runs | 3 passed each run (3.5 s); only kombu's shared `_kombu.binding_deadlines` key remains in DB 15 |
| All tests + coverage | `make test-all` with `TEST_DATABASE_URL`, `TEST_REDIS_URL`, `FUTVERSO_REQUIRE_DB=1`, `FUTVERSO_REQUIRE_REDIS=1` | 149 passed, 0 skipped, 97% coverage (`workers/` 91-100%) |
| OpenAPI | `make openapi-check` | Up to date (no contract change) |
| Workflow lint / security | actionlint with shellcheck 0.11.0; zizmor 1.33.1 `--offline` (default and pedantic) | 0 findings (2 inline ignores: `postgres:17`, `redis:8`) |
| Secrets | `make secrets-scan` (gitleaks 8.30.1) | No leaks |
| Compose config | `docker compose config --quiet`, with and without `--profile workers` | Pass |
| Stack with workers | `WORKER_HEARTBEAT_SECONDS=5 make dev-workers` (warm BuildKit cache) | Exit 0 in 43 s; all services healthy; worker healthy 2.1 s after start (first `inspect ping`) |
| Smoke task | `make worker-smoke` (twice) | `{"task_id": ..., "round_trip_ms": 286.52}` and `280.96` |
| Heartbeat | `make logs SERVICE=worker` | `"worker heartbeat"` JSON line every 5 s with `task_id` and `task_name`; beat logs `Sending due task system-heartbeat` |
| Healthcheck cost | `celery inspect ping` inside the worker, three runs | about 1.0-1.1 s wall, 0.94 s user CPU, 67 MB peak RSS: interval set to 60 s |
| Runtime user | `docker compose exec worker id -u`, same for beat | 10001 |
| Logs and secrets | worker, beat and api logs | JSON lines with no password (`redis://:**@...` masked); only Celery's startup banner is plain text; no task arguments or results logged |
| Redis outage | `docker compose stop redis` | `/health/ready` 200 on the API and through the web proxy; worker logs `Connection to broker lost` and retries; beat logs `Couldn't apply scheduled task` |
| Recovery | `docker compose start redis`, then `make worker-smoke` | Succeeded 7.0 s after the start command (round trip 6.07 s while the worker reconnected); a heartbeat queued during the outage was discarded as expired |
| Warm shutdown | `docker compose stop worker` | 2.2 s (`Warm shutdown (MainProcess)`) |
| `make down` | after `make dev-workers` | Worker and beat removed with the rest; no project containers left |
| `make dev` | without the profile | postgres, redis, api, web only (no worker or beat) |
| Image size | `docker image inspect` before (staging `01f67d1`) and after | 298.3 MB to 335.3 MB locally (+37 MB); 206 MB to 231 MB on the CI runner (`container` job) |

GitHub Actions: [run 51227103915](https://github.com/sthefanoc/futverso/actions/runs/51227103915) on PR #12 (`43e3b8e`): all nine jobs succeeded: `quality` 20 s, `unit` 19 s, `integration` 59 s (Redis 8.12.2, PostgreSQL 17.12; integration 13 passed; all tests 149 passed, 97.29% coverage), `secrets` 7 s, `container` 25 s (`uid=10001, size=231 MB`), `web-container` 48 s, `web` 43 s, `web-e2e` 56 s, `ci-ok` 3 s.

## Pending decisions

Copied from [00-architecture.md §9](00-architecture.md): name/domain/brand; repository and
path; code license; monthly budget and hosting provider; data licenses and coverage;
official annual rules; LGPD policy and email; LLM provider (Stage 09 only); fantasy weights
and economy (Stage 10).

## Technical debt and risks

| Item | Notes |
|---|---|
| Branch protection and CodeQL | Available now that the repository is public. Owner option: require the `ci-ok` check on `staging` and `production`, and enable CodeQL. |
| Python patch drift | CI resolves Python 3.13.14 (uv on the runner) while the sandbox and the container image use 3.13.18; `.python-version` pins only `3.13`. Owner question: pin the patch? |
| `uv audit` is a preview command | Output and flags may change with a uv upgrade; uv is pinned, so re-check `make audit` when bumping uv. Requires `api.osv.dev`. |
| Database encoding | `SQL_ASCII` clusters break the psycopg 3 dialect (text returned as bytes). Compose and CI both initialize PostgreSQL with `--encoding=UTF8`. |
| Local database role | The Compose PostgreSQL user is the image superuser (local development only). Staging and production need separate least-privilege application and migration roles. |
| Redis in Compose | No password, loopback-only port; Celery broker only (the API does not use it). Deployed environments need Redis AUTH and TLS (`rediss://`). Owner decision (resolved 2026-12-21): keep Redis 8 (AGPLv3 option) rather than Valkey. |
| Celery poison messages | `acks_late` + `reject_on_worker_lost` requeue a task that kills its worker every time, forever. Finite retries and a dead-letter table arrive with the Stage 03 jobs model. |
| Celery remote control | `inspect`/`control` broadcasts let any broker client control workers; acceptable on loopback-only Redis (ADR-005). |
| Worker healthcheck cost | `celery inspect ping` starts a Python process (about 1 s CPU); interval 60 s. |
| Celery banner | The worker and beat startup banner is plain multi-line text (passwords masked); everything after it is JSON. |
| Worker and the database | The worker does not wait for `migrate` and opens no DB session yet; add `depends_on: migrate` and a sync SQLAlchemy session with the first DB task. |
| Beat schedule state | `/tmp/celerybeat-schedule` is lost when the container is recreated (only the countdown restarts). |
| `postgres:17` in CI vs pinned in Compose | CI floats on `postgres:17` (security minors, ADR-014); Compose pins `17.12` by digest and relies on Dependabot. Versions can differ briefly. |
| OpenAPI exporter path | Resolved in 01.3 (PR #3 review follow-up item 6): outside a source checkout the exporter requires `--output`. |
| Image size | The API image is 231 MB on the CI runner since 01.5a (206 MB before Celery; +37 MB in the local store), mostly the Debian slim base. The web image is 288 MB on the CI runner (408 MB in the local containerd store, whose size counts compressed content plus unpacked layers); most of it is the Node base. Revisit if deployment size matters. |
| Docs layout | Specs live at `docs/NN-*.md`, while 00 §4 shows `docs/{adr,architecture,stages,blog}/`. Moving specs into `docs/stages/` is deferred. |
| Problem `type` | All problems use `about:blank` until a public domain/URI scheme for problem types is decided. |
| pytest-socket | Resolved in 01.3 without changes: tests run on the host against the Compose PostgreSQL on `127.0.0.1` (same model as the CI service container); the runtime image has no dev dependencies, so there is no test container. |
| Reloader output | With `--reload`, uvicorn's supervisor prints a few plain-text startup lines before the app configures JSON logging. Production runs without `--reload`. |
| PostgreSQL error text | `hide_parameters=True` hides bound values, but some server messages quote input (e.g. `invalid input syntax for type integer: "..."`) and reach logged tracebacks. Consider scrubbing exception text or validating input before it reaches SQL. |
| uv version in CI | `UV_VERSION` in `.github/workflows/api-ci.yml` must match the uv image in `apps/api/Dockerfile`. Dependabot updates only the image, so bump the variable manually with each uv PR. |
| hadolint image in CI | `HADOLINT_IMAGE` in `.github/workflows/api-ci.yml` is pinned by tag and digest inside an environment variable, which Dependabot does not update. Bump it manually. |
| Dependabot major/minor ignores | Dependabot ignores PostgreSQL/Redis majors and Python base minors/majors (data-volume and `requires-python` safety). Those upgrades are manual (PostgreSQL: dump/restore, see README and ADR-015). |
| hatchling | Pinned to `hatchling==1.33.0` in 01.3. uv does not lock build requirements and Dependabot may not bump them, so update it manually. |
| Web CSP | `script-src 'unsafe-inline'` (Next.js inline bootstrap). A nonce-based CSP needs dynamic rendering of every page. |
| TypeScript 6/7 | Blocked by the TypeScript ESLint peer range of `eslint-config-next`; stays on 5.9.3 (Dependabot ignores the major). |
| ESLint 10 | Blocked by plugins in `eslint-config-next`; ESLint 9 is marked deprecated upstream (Dependabot ignores the major). |
| Node patch drift | `.nvmrc` pins only `26`; local 26.15.1, CI resolved 26.13.1 (`actions/setup-node`). |
| `minimumReleaseAge` | The 7-day cooldown also delays security fixes; use `minimumReleaseAgeExclude` explicitly when needed. |
| Corepack | Not bundled with Node 26; pnpm is installed with npm (`npm install -g pnpm@12.30.1`). |
| Workflow file name | The workflow is named "CI" but the file is still `api-ci.yml`. |
| `make test-all` | Still API-only (with coverage); web tests run in `make test` / `make test-web`. |
| shadcn/ui and ECharts | In ADR-004 but not added until a screen needs them (Stage 05). |
| Playwright browsers in CI | `web-e2e` downloads Chromium on every run (no cache). |
| `server-only` | Not used; server modules are imported only by the Route Handler. |
| `API_INTERNAL_URL` and `.env` | Make does not read it from `.env`; pass it as a Make variable. |
| `next start` with standalone output | `make start-web` and the Playwright `webServer` print `"next start" does not work with "output: standalone"` and serve normally (verified). The image runs `node apps/web/server.js`; Playwright does not test that entrypoint (the CI `web-container` smoke test does). |
| `sharp` in the web image | Next.js traces `@img/sharp-libvips` (19 MB) into the standalone output although the app does not optimise images yet. |
| Web image on arm64 | Built and tested on linux/amd64 only (sandbox and CI). The base image is multi-arch; arm64 hosts (Apple silicon) are untested. |
| npm `allowScripts` warning | Installing pnpm with npm in the web image prints a warning that pnpm's install scripts are not covered by `allowScripts`; pnpm works. |
| Docker Hub rate limits | The web image pulls `node` from Docker Hub; anonymous pulls can hit 429 (local and CI). Retry, or log in to Docker Hub. |
| Web port vs `make dev-web` | The web container and `make dev-web` both default to port 3000; stop the container or set `WEB_PORT`. |
| Proxy and client IP | The web proxy does not forward `x-forwarded-for`; the API sees the web server as the client. Decide on trusted proxies before any per-client logic in the API (PR #7 review item 2). |
| Proxy body cap | Resolved in PR #7: bodies are buffered under the 5 s deadline with a 1 MiB cap (over the cap: 502). Raise the cap or stream deliberately when large responses exist. |
| Framework-level errors on `/api` | An invalid percent-encoding (e.g. `/api/v1/%E0%A4%A`) or `TRACE` gets a plain-text 500 from Next.js before the Route Handler runs, not Problem Details. Nothing reaches the API. |
| Dependabot and pnpm 12 | Dependabot's npm support may lag pnpm 12 lockfiles. Check the logs of the first Monday run. |
| Dependabot and the release cooldown | A Dependabot lockfile refresh can pull a transitive dependency younger than `minimumReleaseAge`. pnpm then rejects it and the PR goes red (fails safe); wait for the cooldown or add an explicit exclusion. |
| HTTP client in lifespan | 01-setup step 2 mentions an HTTP client in the lifespan; none is created until a feature needs one. |

## Next recommended task

Task 01.5b, after 01.5a is merged: the CI `compose-smoke` job (the full
`docker compose up` with the `workers` profile, persistence across restart and the Redis
outage), the README clean-clone pass, and the Stage 01 acceptance checklist and closure.
