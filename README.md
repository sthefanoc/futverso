# Futverso

Plataforma de análise, simulação e jogos de futebol brasileiro.

A documentação técnica está na pasta `docs/`.

## Overview

Futverso is a modular football analytics, simulation, gaming and fantasy platform. It is
built as a modular monolith in a monorepo: a FastAPI backend backed by PostgreSQL, with a
Next.js frontend, Redis and Celery arriving in later Stage 01 tasks.

> Status: Stage 01 (project foundation) is in progress. Only the backend API foundation
> (`apps/api`) exists so far. See [development progress](docs/development-progress.md).

## Prerequisites

- Python 3.13 (pinned in `apps/api/.python-version`; uv can install it for you).
- [uv](https://docs.astral.sh/uv/) 0.11 or newer.
- PostgreSQL 17 (target version). PostgreSQL 16 is known to work locally. Create the
  cluster or database with UTF-8 encoding (for example `initdb -E UTF8` or
  `createdb -E UTF8 -T template0 ...`); `SQL_ASCII` databases are not supported because
  psycopg 3 then returns text as bytes.
- GNU Make.

## Quick start

```bash
cp .env.example .env        # then edit DATABASE_URL to point at your PostgreSQL
make setup                  # uv sync --locked inside apps/api
make migrate                # alembic upgrade head
make dev-api                # http://127.0.0.1:8000
```

Then:

```bash
curl -i http://127.0.0.1:8000/health/live      # 200 {"status":"ok"}
curl -i http://127.0.0.1:8000/health/ready     # 200 {"status":"ready"} or 503 {"status":"not_ready"}
curl -i http://127.0.0.1:8000/api/v1/version   # {"service":"futverso-api","version":"0.1.0","commit":"unknown"}
```

Interactive docs are served at `/docs` and `/redoc` when `APP_ENV` is `local` or `test`
(override with `API_DOCS_ENABLED`). `/openapi.json` is always available.

The Makefile passes the root `.env` to every command when it exists; the application itself
only reads the process environment.

## Make targets

| Target | What it does |
|---|---|
| `make help` | List targets. |
| `make setup` | Install the locked environment (`uv sync --locked`). |
| `make lock-check` | Fail if `apps/api/uv.lock` is out of sync with `pyproject.toml` (`uv lock --check`). |
| `make lint` | `ruff check`, `ruff format --check`, `pyright` (strict for `src/`). |
| `make format` | Apply Ruff fixes and formatting. |
| `make test` | Unit and API tests. No database needed. |
| `make test-integration` | Tests against a real PostgreSQL (`TEST_DATABASE_URL` required). |
| `make test-all` | Every test with coverage; fails under 85%. |
| `make migrate` | `alembic upgrade head`. |
| `make migrate-check` | `alembic check`: fail if the models and the migrated schema drift. |
| `make openapi` | Regenerate `apps/api/openapi.json`. |
| `make openapi-check` | Fail if `apps/api/openapi.json` is out of date. |
| `make audit` | Audit locked dependencies (runtime and dev) for known vulnerabilities (`uv audit`, OSV). Needs network. |
| `make secrets-scan` | Scan the full git history for secrets with gitleaks (`GITLEAKS=/path/to/gitleaks` if not on `PATH`). |
| `make dev-api` | Run the API with auto-reload. |

Docker Compose, the web app and Celery are added by later Stage 01 tasks (01.3–01.5).

## Continuous integration

The `API CI` workflow ([.github/workflows/api-ci.yml](.github/workflows/api-ci.yml),
[ADR-014](docs/adr/ADR-014-ci-pipeline-github-actions.md)) runs on every pull request to
`staging` or `production`, on every push to those branches and on manual dispatch. There
are no path filters. Superseded runs of the same pull request are cancelled; push runs are
not. The workflow only has `contents: read` and uses no secrets.

| Job | Steps (reproduce locally with) |
|---|---|
| `quality` | `make lock-check`, `make setup`, `make lint`, `make openapi-check`, `make audit` |
| `unit` | `make setup`, `make test` |
| `integration` | PostgreSQL 17 service (UTF-8); version/encoding probe; `make migrate`, `make migrate-check`, `FUTVERSO_REQUIRE_DB=1 make test-integration`, `FUTVERSO_REQUIRE_DB=1 make test-all` |
| `secrets` | Checksum-verified gitleaks binary; `make secrets-scan` over the full history |
| `ci-ok` | Fails unless all four jobs succeeded. This is the single check to require in branch protection. |

To reproduce the integration job, point `TEST_DATABASE_URL` and `DATABASE_URL` at an empty
UTF-8 database on `127.0.0.1` whose role has `CREATEDB`, then run the targets above.
`make audit` queries `api.osv.dev`; if OSV is unreachable or down, the target (and the CI
`quality` job) fails rather than passing silently, so re-run it once the service is back.

Dependabot ([.github/dependabot.yml](.github/dependabot.yml)) proposes weekly updates
(Monday 06:00 America/Sao_Paulo, 7-day cooldown) for uv in `apps/api` (minor and patch
grouped, `build:` commits) and for GitHub Actions (grouped, `ci:` commits), targeting
`staging`. GitHub reads `dependabot.yml` from the default branch, which is `staging`, so
updates start once this file is merged there. Dependabot pull requests are never
auto-merged.

## Tests

```bash
make test                                   # no PostgreSQL required
export TEST_DATABASE_URL=postgresql+psycopg://futverso:change-me@localhost:5432/futverso_test
make test-integration                       # fails if TEST_DATABASE_URL is missing
make test-all                               # coverage report, --cov-fail-under=85
```

Integration tests create and drop uniquely named scratch databases on the same server for
the migration round trip, so the role in `TEST_DATABASE_URL` needs `CREATEDB`. Tests never
use SQLite and block outbound network access (only loopback hosts are allowed).

## OpenAPI contract

`apps/api/openapi.json` is a committed artifact generated by
`python -m futverso.cli.openapi export` (`make openapi`). Regenerate and commit it whenever
the API changes; `make openapi-check` verifies it is in sync. See
[ADR-013](docs/adr/ADR-013-openapi-contract-artifact.md).

## Repository layout

```text
apps/api/                     FastAPI service (src/futverso), Alembic migrations, tests
docs/                         Product and stage specifications (Portuguese)
docs/adr/                     Architecture decision records
docs/blog/                    Technical articles, one per stage
docs/development-progress.md  Stage and task tracking
Makefile                      Developer commands
.env.example                  Placeholder configuration
```

## Documentation

- [Architecture and global standards](docs/00-architecture.md)
- [Stage specifications index](docs/README.md)
- [Architecture decision records](docs/adr/README.md)
- [Development progress](docs/development-progress.md)
- [API service README](apps/api/README.md)
