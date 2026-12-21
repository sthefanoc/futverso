---
title: "A CI pipeline you can reproduce with make: GitHub Actions for a FastAPI monorepo"
slug: ci-pipeline
date: 2026-12-21
tags: [ci, github-actions, postgresql, uv, security]
summary: "How Futverso's API CI was designed: every job runs the same Makefile targets developers run, a real PostgreSQL 17 service with a version and encoding probe, SHA-pinned actions, a checksum-verified gitleaks binary, uv audit, an always-run aggregator check and Dependabot targeting staging. Includes what we verified locally and the first green run on PostgreSQL 17.12."
status: draft
---

# A CI pipeline you can reproduce with make

## Context

Futverso is a football analytics and games platform built as a modular monolith: a FastAPI
backend on PostgreSQL today, with a Next.js frontend, Redis and Celery arriving later in
Stage 01. Task 01.1 delivered the API foundation: settings, Problem Details errors, request
IDs, an async SQLAlchemy session, health probes, async Alembic and a committed OpenAPI
contract. It shipped with 111 tests and 97% coverage, all run by hand.

Task 01.2 turns those manual checks into continuous integration. The repository is private
on a personal GitHub Free account, which shapes several decisions: Actions minutes are
metered, branch protection is not available, and paid security products are out.

## Problem

The specification asked for a lot in one line: lockfile sync, lint and type checks, unit
tests, integration tests and migrations on a real PostgreSQL 17, the OpenAPI export, a
secrets scan and a dependency audit, plus automated dependency updates. Underneath that are
quieter requirements:

- **CI must not drift from local development.** If CI runs commands nobody runs locally,
  red builds become archaeology.
- **No false greens.** Skipped integration tests, a wrong database version or a
  non-UTF-8 cluster must fail the build, not pass it.
- **Least privilege.** The workflow must be safe to run on pull requests, including
  Dependabot's, without secrets or write tokens.
- **Supply chain.** Every third-party piece that runs in CI is a dependency too.

## Alternatives considered

### Path filters vs always-run

Path filters (`on.pull_request.paths: [apps/api/**]`) save minutes on docs-only PRs. The
catch: a filtered workflow does not report at all on PRs it skips, so a required check
stays "expected" forever, and an unrequired one silently does nothing. We chose to always
run, and to add an aggregator job (`ci-ok`) that is the single check to require once branch
protection is available. The cost is minutes on every PR.

### gitleaks-action vs the gitleaks binary

`gitleaks/gitleaks-action` requires a license key for organization-owned repositories and
is one more third-party action with access to the job. The gitleaks CLI itself is MIT
licensed and ships as a static binary. We download a pinned release and verify its SHA-256
against a value committed in the workflow, so changing the scanner is a reviewed diff.

### pip-audit vs uv audit

`pip-audit` would need `uv export` to a requirements file first, plus another pinned tool.
uv 0.11 ships `uv audit`, which reads `uv.lock` directly and queries OSV. It is a preview
command, so we verified its behavior before relying on it (see below) and acknowledge the
preview explicitly with `--preview-features audit-command`. Because uv is pinned in CI,
its behavior only changes with an explicit upgrade.

### CodeQL

CodeQL code scanning is not available for private repositories without GitHub Advanced
Security. Ruff, Pyright in strict mode for `src/`, gitleaks and the audit cover the
specification for now.

## Implementation

Everything lives in `.github/workflows/api-ci.yml`, `.github/dependabot.yml` and four new
Makefile targets.

### Makefile first

CI only calls `make`. The new targets are small:

```makefile
lock-check: ## Fail if apps/api/uv.lock is out of sync with pyproject.toml (uv lock --check)
	cd $(API_DIR) && uv lock --check

migrate-check: ## Fail if the models and the migrated database schema drift (alembic check)
	cd $(API_DIR) && $(UV_RUN) alembic check

audit: ## Audit locked dependencies for known vulnerabilities (uv audit, OSV)
	cd $(API_DIR) && uv audit --locked --preview-features audit-command

secrets-scan: ## Scan the full git history for secrets (gitleaks, must be on PATH)
	@command -v $(GITLEAKS) >/dev/null 2>&1 || { \
		echo "error: gitleaks not found on PATH (set GITLEAKS=/path/to/gitleaks)." >&2; \
		echo "Install it from https://github.com/gitleaks/gitleaks/releases" >&2; \
		exit 127; }
	$(GITLEAKS) git --redact --exit-code 1 --no-banner .
```

### Triggers, permissions and concurrency

```yaml
on:
  pull_request:
    branches: [staging, production]
  push:
    branches: [staging, production]
  workflow_dispatch:

permissions:
  contents: read

concurrency:
  group: ${{ github.workflow }}-${{ github.event.pull_request.number || github.ref }}
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}

env:
  UV_LOCKED: "1"
  UV_VERSION: "0.11.32"
```

New commits to a PR cancel the previous run; pushes to `staging` and `production` are
never cancelled, so every merged commit gets a complete result. `UV_LOCKED=1` makes every
`uv run` refuse to re-lock, and `actions/checkout` runs with `persist-credentials: false` so
no token is left in `.git/config` for later steps.

Every `uses:` is pinned to a full commit SHA, resolved with `git ls-remote` against the tag:

```yaml
- uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
- uses: astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951 # v10.4.2
```

### PostgreSQL 17 as a service container

```yaml
services:
  postgres:
    image: postgres:17 # zizmor: ignore[unpinned-images]
    env:
      POSTGRES_USER: futverso
      # Non-secret placeholder for an ephemeral, job-scoped container ...
      POSTGRES_PASSWORD: futverso-ci
      POSTGRES_DB: futverso_test
      POSTGRES_INITDB_ARGS: --encoding=UTF8
    options: >-
      --health-cmd "pg_isready -U futverso -d futverso_test"
      --health-interval 5s
      --health-timeout 5s
      --health-retries 10
    ports:
      - 5432:5432
env:
  TEST_DATABASE_URL: postgresql+psycopg://futverso:futverso-ci@127.0.0.1:5432/futverso_test
  DATABASE_URL: postgresql+psycopg://futverso:futverso-ci@127.0.0.1:5432/futverso_test
  FUTVERSO_REQUIRE_DB: "1"
```

Two details matter. The test suite runs with pytest-socket, which only allows loopback
hosts, so the URL uses `127.0.0.1` rather than the service name. And `FUTVERSO_REQUIRE_DB=1`
turns "no database" from a skip into a failure.

### The probe: trust, but record

A floating `postgres:17` tag picks up minor (security) releases automatically, but then
"which PostgreSQL did this run use?" needs an answer. The first step asks the server:

```bash
if ! probe="$(docker exec "$PG_CONTAINER" psql -U futverso -d futverso_test -v ON_ERROR_STOP=1 -tA -F '|' \
  -c "select version(), current_setting('server_encoding'), current_setting('server_version_num')")"; then
  echo "::error title=PostgreSQL::could not query the postgres service container"
  exit 1
fi
IFS='|' read -r pg_version pg_encoding pg_version_num <<< "$probe"
echo "::notice title=PostgreSQL::${pg_version} (server_version_num=${pg_version_num}, encoding=${pg_encoding})"
# ... appended to $GITHUB_STEP_SUMMARY ...
if [[ "$pg_encoding" != "UTF8" ]]; then exit 1; fi
if ! [[ "$pg_version_num" =~ ^[0-9]+$ ]] || (( pg_version_num < 170000 )); then exit 1; fi
```

The encoding check exists because 01.1 found that `SQL_ASCII` clusters make psycopg 3
return text as bytes. Results are emitted as `::notice` annotations, which stay readable
through the checks API even where raw job logs are not.

After the probe the job runs `make migrate`, `make migrate-check`, `make test-integration`
and `make test-all`. The test steps parse pytest's summary line and fail if any test was
skipped, so a silently skipped integration suite cannot pass.

### The aggregator

```yaml
ci-ok:
  needs: [quality, unit, integration, secrets]
  if: always()
  runs-on: ubuntu-24.04
  timeout-minutes: 2
  steps:
    - name: Require every job to succeed
      env:
        QUALITY: ${{ needs.quality.result }}
        UNIT: ${{ needs.unit.result }}
        INTEGRATION: ${{ needs.integration.result }}
        SECRETS: ${{ needs.secrets.result }}
      run: |
        status=0
        for job in QUALITY UNIT INTEGRATION SECRETS; do
          result="${!job}"
          if [[ "$result" != "success" ]]; then status=1; fi
        done
        exit "$status"
```

`if: always()` matters: without it, a failed dependency makes `ci-ok` *skipped*, and a
skipped required check counts as passing in some branch protection setups.

### Dependabot

Two ecosystems, weekly on Monday 06:00 São Paulo time, grouped, targeting `staging`, with
a 7-day cooldown so brand-new releases have time to be yanked before we see them:

```yaml
- package-ecosystem: uv
  directory: /apps/api
  target-branch: staging
  open-pull-requests-limit: 5
  cooldown:
    default-days: 7
  groups:
    python-minor-patch:
      patterns: ["*"]
      update-types: [minor, patch]
  commit-message:
    prefix: build
    include: scope
```

The `github-actions` entry is the same shape with a `ci` prefix and one group for all
actions, which keeps the SHA pins fresh.

## Tests and results

### Local validation

All run on 2026-12-21 with Python 3.13.18 and uv 0.11.32 on a fresh UTF-8 PostgreSQL 16.15
cluster (the sandbox has no PostgreSQL 17 and no Docker):

| Check | Result |
|---|---|
| `make lock-check`, `make setup`, `make lint` | Pass (Ruff clean, Pyright 0 errors) |
| `make test` | 101 passed, 10 deselected |
| `make openapi-check` | Up to date |
| `make migrate`, `make migrate-check` | Baseline applied; no new upgrade operations |
| `FUTVERSO_REQUIRE_DB=1 make test-integration` | 10 passed, 0 skipped |
| `FUTVERSO_REQUIRE_DB=1 make test-all` | 111 passed, 97.35% coverage |
| `make secrets-scan` (gitleaks 8.30.1) | No leaks over the full history, in about 0.2 s; no allowlist needed |
| actionlint 1.7.12 (with shellcheck) | 0 findings |
| zizmor 1.33.1, pedantic persona | 0 findings, one inline-justified ignore (`postgres:17` floating tag) |
| `check-jsonschema --builtin-schema vendor.dependabot` | Valid |

Negative checks, all reverted afterwards:

- Changing a route summary made `make openapi-check` fail.
- Adding a scratch table to `Base.metadata` made `make migrate-check` fail with `add_table`.
- `gitleaks dir` on a temporary file with a fake AWS key found 2 leaks and exited 1.
- The probe script, run against the local PostgreSQL 16 cluster, failed with
  `server_version_num is '160015', expected >= 170000`; against a `SQL_ASCII` database it
  failed on the encoding; with an unreachable container it failed with a clear error.
- The integration step, run without a database and with `FUTVERSO_REQUIRE_DB=0`, reported
  `3 passed, 7 skipped` and failed on the skip guard.

`uv audit` could not reach `api.osv.dev` from the sandbox; it exited 2, which confirmed that
an OSV outage fails the target instead of passing. To check the rest of its behavior without
the real service, it was pointed (`--service-url`) at a small mock OSV server on loopback:
exit 0 with no findings, exit 1 when two packages were reported vulnerable, 46 packages
audited by default and 29 with `--no-dev`, so the dev group is included.

### On GitHub

The first runs on PR #4
([run 50700688716](https://github.com/sthefanoc/futverso/actions/runs/50700688716) and three
more) never started. Every job, including `ci-ok`, failed after about two seconds with no
steps, and the check annotations said: "The job was not started because recent account
payments have failed or your spending limit needs to be increased." That was an account
billing block on a private repository, not a workflow problem. One useful observation came
out of it: the aggregator reported failure too, so an infrastructure outage shows up as red,
not as a green PR.

After the owner made the repository public, a `workflow_dispatch` run on `staging`
([run 50702958575](https://github.com/sthefanoc/futverso/actions/runs/50702958575)) passed
every job: `quality` in 17 s, `unit` in 20 s, `integration` in 36 s, `secrets` in 10 s and
`ci-ok` in 3 s. The annotations recorded:

```text
PostgreSQL: PostgreSQL 17.12 (Debian 17.12-1.pgdg13+1) ... (server_version_num=170012, encoding=UTF8)
Python: Python 3.13.14 / uv 0.11.32 (x86_64-unknown-linux-gnu)
Unit tests: 101 passed, 10 deselected in 2.10s
Integration tests: 10 passed, 101 deselected in 1.46s
All tests: 111 passed in 2.62s; Total coverage: 97.35%
```

The suite had only run on PostgreSQL 16.15 before; this was its first run on 17. Note the
Python patch: uv picked 3.13.14 on the runner while the sandbox used 3.13.18, because
`.python-version` pins only the minor version.

## Trade-offs

- **Minutes.** Always-run costs minutes on every PR. That mattered while the repository was
  private (2,000 included minutes per month on the Free plan); standard runners are free
  for public repositories, which it now is.
- **Floating `postgres:17`.** Runs are not bit-for-bit repeatable across minor releases.
  We accept that for automatic security fixes and record the exact version on every run.
- **Preview `uv audit`.** Fewer moving parts than pip-audit, at the cost of a preview
  command; pinning uv contains the risk.
- **Dependabot and the default branch.** GitHub reads `dependabot.yml` only from the
  default branch. The default branch was switched from `main` to `staging` during this
  task, so updates start as soon as the file merges into `staging`.
- **No enforcement yet.** Branch protection was not available while the repository was
  private. It is public now, so requiring `ci-ok` and enabling CodeQL are available and left
  for the owner to decide.

## Lessons learned

- **Make CI a thin layer over `make`.** Every failure in CI can be reproduced with the same
  command locally, and every new check had to become a documented target first.
- **Test the glue too.** The probe and the skip guard are small shell scripts, but they are
  what stands between "PostgreSQL 16 by accident" and a green build. Running them against a
  real database with the wrong version and the wrong encoding proved they fail when they
  should.
- **Verify preview tools before trusting them.** A mock service on loopback was enough to
  prove that `uv audit` fails on findings and audits dev dependencies.
- **Plan for logs you cannot read.** Emitting results as annotations made the run inspectable
  through the checks API, which is how the billing failure was diagnosed.

## Next steps

- Task 01.3: Dockerfile and Docker Compose (api, PostgreSQL 17, Redis, one-shot migration).
- Task 01.4 extends CI with the web app and the generated API client diff; 01.5 adds a
  Compose smoke test.
