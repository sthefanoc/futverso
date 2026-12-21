# ADR-011: Reproducible builds, lockfiles and documented runtime versions

- Status: Accepted
- Date: 2026-12-20

## Context

Contributors, CI and deployments must resolve the same dependency graph and run on known
runtime versions. Stage 01 asks to confirm the proposed versions (Python 3.13, Node LTS,
PostgreSQL 17, Redis 7+) and record the exact versions resolved.

## Decision

- Python dependencies are managed with uv. `pyproject.toml` declares lower bounds only;
  `apps/api/uv.lock` pins exact versions and is committed. `uv lock --check` must pass and
  `make setup` installs with `uv sync --locked`.
- Python: `requires-python = ">=3.13,<3.14"`, `.python-version` = `3.13`.
- Build backend: hatchling (src layout, package `futverso`).
- PostgreSQL 17 is the target server version. Databases must use UTF-8 encoding.
- Redis 7+ and Node LTS are deferred to tasks 01.3 and 01.4, which will pin them.

### Versions resolved for task 01.1

| Component | Version |
|---|---|
| Python | 3.13.18 |
| uv | 0.11.32 |
| fastapi | 0.168.3 |
| starlette | 1.11.2 |
| uvicorn | 0.58.0 |
| pydantic | 2.14.4 |
| pydantic-core | 2.50.5 |
| pydantic-settings | 2.16.4 |
| sqlalchemy | 2.1.10 |
| greenlet | 3.5.6 |
| psycopg / psycopg-binary | 3.3.10 |
| alembic | 1.20.1 |
| anyio | 4.16.0 |
| httpx (dev) | 0.29.0 |
| pytest (dev) | 9.2.0 |
| pytest-asyncio (dev) | 1.5.0 |
| pytest-cov (dev) | 7.1.0 |
| pytest-socket (dev) | 0.8.1 |
| ruff (dev) | 0.17.8 |
| pyright (dev) | 1.1.414 |

### Database version used for validation

- Local sandbox: PostgreSQL 16.15 (the only server available there; Docker was not
  available). All integration and migration tests passed on it.
- PostgreSQL 17 will be verified in CI from task 01.2 (service container) and in Docker
  Compose from task 01.3.

### Verified in CI (task 01.2)

- CI configuration ([ADR-014](ADR-014-ci-pipeline-github-actions.md)): `ubuntu-24.04`
  runners, uv `0.11.32` (pinned in `setup-uv`), Python from `apps/api/.python-version`
  (`3.13`, the exact patch is logged by every job), PostgreSQL from the `postgres:17` service
  image. The integration job fails unless `server_version_num >= 170000` and the encoding is
  `UTF8`, and records `version()` in the job summary.
- `postgres:17` is a floating major tag: runs pick up 17.x minor releases (security fixes)
  without a commit, at the cost of runs not being bit-for-bit repeatable. The probe makes
  the exact version of every run visible.
- **Status: pending.** The first runs on PR #4 (2026-12-21) did not start: GitHub reported
  "The job was not started because recent account payments have failed or your spending
  limit needs to be increased". The exact PostgreSQL 17 version and Python patch will be
  recorded here from the first successful run. Locally, the 01.2 targets were re-validated
  on PostgreSQL 16.15 (see [development progress](../development-progress.md)).

## Consequences

- Dependency upgrades are explicit lockfile changes, proposed weekly by Dependabot
  (`.github/dependabot.yml`, task 01.2) once that file is merged into the default branch,
  `staging`.
- The PostgreSQL 16 vs 17 gap stays a tracked risk until the CI integration job has run on
  17 (blocked by account billing at the time of writing) and Compose (01.3) runs on it.
  Nothing in 01.1 uses 17-only features.
- The hatchling build requirement is not pinned by `uv.lock`; pin it if builds ever drift.

## References

- [docs/00-architecture.md §2 (ADR-011)](../00-architecture.md)
- [docs/01-setup.md](../01-setup.md), implementation step 1
