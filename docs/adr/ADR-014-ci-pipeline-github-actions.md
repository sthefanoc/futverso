# ADR-014: API CI pipeline on GitHub Actions

- Status: Accepted
- Date: 2026-12-21

## Context

Stage 01 asks for CI that checks lockfile sync, lint and types, unit tests, PostgreSQL
integration tests, migrations from zero to head and the OpenAPI export (01-setup step 6),
plus a secrets scan and a dependency audit (00 §7), all without paid services. The
repository is private on a personal Free account, so Actions minutes are metered and
branch protection/rulesets are not available.

## Decision

- **One workflow, `.github/workflows/api-ci.yml` (`API CI`)**, triggered by
  `pull_request` and `push` on `staging` and `production`, and by `workflow_dispatch`.
  No `pull_request_target` or `workflow_run`.
- **Always run, no path filters.** A path-filtered required check never reports on PRs
  that do not touch the filtered paths, which blocks or silently skips them. Running
  everything on every PR costs minutes but keeps the result unambiguous.
- **Jobs call Makefile targets** (`lock-check`, `setup`, `lint`, `openapi-check`, `audit`,
  `test`, `migrate`, `migrate-check`, `test-integration`, `test-all`, `secrets-scan`), so
  every job can be reproduced locally. Inline shell is limited to infrastructure glue.
- **Aggregator job `ci-ok`** (`needs` all jobs, `if: always()`, fails unless every result is
  `success`) gives one stable check name to require once branch protection is available.
- **Integration on a `postgres:17` service container** reached over `127.0.0.1` (pytest-socket
  only allows loopback). A probe step records `version()`, `server_version_num` and
  `server_encoding` and fails unless the server is 17+ and UTF-8. The floating major tag is
  deliberate: CI follows 17.x minor (security) releases and the probe records the exact
  version of every run.
- **Supply chain:** every `uses:` is pinned to a full commit SHA with a version comment;
  only `actions/checkout` and `astral-sh/setup-uv` are used; uv is pinned (`0.14.0`);
  `UV_LOCKED=1`; top-level `permissions: contents: read`; `persist-credentials: false`;
  no secrets. Concurrency cancels superseded PR runs only.
- **Secrets scan: gitleaks release binary**, downloaded from GitHub releases and verified
  against a SHA-256 committed in the workflow, run as `gitleaks git` over the full history
  with `--redact`. Not `gitleaks-action`, which requires a `GITLEAKS_LICENSE` key for
  organization-owned repositories and adds another third-party action; the MIT-licensed
  binary needs neither.
- **Dependency audit: `uv audit`** against OSV, auditing `uv.lock` including the dev group.
  Chosen over `pip-audit` because it reads `uv.lock` directly (no export step) and ships with
  the pinned uv. It is a preview command in uv 0.14 (acknowledged with
  `--preview-features audit-command`); because uv is pinned, behavior only changes with an
  explicit uv upgrade. A lookup failure (OSV outage) fails the job.
- **No CodeQL or hosted coverage services** (not free for private repositories / not needed).
- **Dependabot** (`.github/dependabot.yml`) for `uv` (`/apps/api`) and `github-actions`
  (`/`), weekly, grouped, targeting `staging`, with a 7-day cooldown. Never auto-merged.

## Consequences

- Every PR spends minutes on all jobs, even docs-only PRs.
- The PostgreSQL minor version can change between runs; the probe makes that visible.
- `uv audit` output or flags may change when uv is upgraded; re-check the `audit` target
  then. Network access to `api.osv.dev` is required.
- Dependabot reads `dependabot.yml` from the default branch (`staging`), so it starts once
  this file is merged.
- `ci-ok` cannot be enforced until branch protection is configured. Update (2026-12-21):
  the repository is now public, so Actions minutes are no longer metered and branch
  protection (requiring `ci-ok`) and CodeQL are available; enabling them is an owner
  decision.

## Update (2026-12-21, task 01.4a)

The workflow display name changes from "API CI" to "CI"; the file stays
`.github/workflows/api-ci.yml` (renaming it is debt, to avoid breaking links and run
history). API jobs now call the `-api` Make targets. Two jobs are added and required by
`ci-ok`:

- `web`: pnpm from `packageManager` (`pnpm/action-setup` v6.1.1), Node from `.nvmrc`
  (`actions/setup-node` v7.2.0 with the pnpm store cache), `make setup-web`,
  `make client-check`, `make lint-web`, `make test-web`, `make build-web`, `make audit-web`.
- `web-e2e`: same setup, `playwright install --with-deps chromium`, `make e2e-web`; the
  Playwright report is uploaded only on failure (`actions/upload-artifact` v7.0.2, 7 days).

Dependabot gains an `npm` entry for the root workspace (weekly, 7-day cooldown, minor and
patch grouped, `build:` commits; TypeScript, ESLint and `@types/node` majors ignored).

## Update (2026-12-21, task 01.4b)

A `web-container` job is added and required by `ci-ok` (eight jobs). It lints
`apps/web/Dockerfile` with the same pinned hadolint image, builds the web image from the
repository root, fails if it runs as root, reports its size, and smoke-tests the container
alone: healthy within 60 s, `/` contains `lang="pt-BR"`, and `/api/health/ready` answers
`502 application/problem+json` because `API_INTERNAL_URL` points at a closed port. The
container is always removed. Dependabot gains a `docker` entry for `/apps/web` (Node base
minor and patch, majors ignored; ADR-011).

## Update (2026-12-23, task 01.5a)

The `integration` job gains a `redis:8` service container (floating major tag, same policy
as `postgres:17`) for the Celery round-trip tests, a probe step that records
`redis_version` and fails below 8, and `TEST_REDIS_URL=redis://127.0.0.1:6379/15` with
`FUTVERSO_REQUIRE_REDIS=1`, so a missing Redis fails instead of skipping. The job count is
unchanged (nine); the full Compose smoke job is task 01.5b.

## Update (2026-12-23, task 01.5b)

A `compose-smoke` job is added and required by `ci-ok` (ten jobs in total, nine of them
required by `ci-ok`). It runs `make compose-smoke`, which calls
`scripts/compose-smoke.sh`, so developers run exactly the same steps locally. The script:

- uses a dedicated Compose project (`futverso-smoke`) with the `workers` profile, so it
  never touches a developer's `futverso` volumes;
- pulls `postgres` and `redis` and builds both images with exponential-backoff retries
  (Docker Hub rate limits);
- runs `docker compose up --wait` and probes `/` (pt-BR), `/api/health/ready` and
  `/api/v1/version` through the web proxy (the commit must equal `github.sha`),
  `/health/live` on the API, `alembic_version` against `alembic heads`, a
  `futverso.system.ping` round trip and a beat heartbeat (`WORKER_HEARTBEAT_SECONDS=5`);
- stops Redis for a few seconds (readiness must stay 200 on the API and through the
  proxy), starts it again and requires another ping;
- writes a sentinel row in a `compose_smoke` schema, runs `down` without `-v` and
  `up --wait`, requires the row and drops the schema;
- reads the ports and database credentials from `docker compose config` (so a root `.env`
  applies exactly as for `make dev`) and fails if the effective database password appears
  in any service log;
- on failure dumps `ps --all` and every service log; on any exit writes a results table to
  the step summary and runs `down --volumes --remove-orphans`. A final `if: always()` step
  repeats the teardown in case the step was cancelled.

There is no Docker layer cache: the `type=gha` cache backend needs the Actions runtime
token through an extra third-party action, and the cold build is small. Revisit when the
job regularly exceeds about six minutes.

## Update (2026-12-23, uv 0.14.0)

`UV_VERSION` moves from 0.11.32 to 0.14.0, together with the uv image in
`apps/api/Dockerfile` ([PR #6](https://github.com/sthefanoc/futverso/pull/6)). Dependabot
updates the image but not the workflow variable, so every uv upgrade needs a manual change
here. `uv audit` is still a preview command in 0.14 and accepts the same flags.

## References

- [docs/00-architecture.md §5, §7](../00-architecture.md)
- [docs/01-setup.md](../01-setup.md), implementation step 6
- [ADR-011](ADR-011-reproducible-builds-and-runtime-versions.md),
  [ADR-013](ADR-013-openapi-contract-artifact.md)
