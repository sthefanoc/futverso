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
- Build backend: hatchling, pinned to `hatchling==1.33.0` in `[build-system].requires`
  (task 01.3; uv does not lock build requirements). Bump it manually.
- PostgreSQL 17 is the target server version. Databases must use UTF-8 encoding.
- Redis is pinned to 8.12.2 in Docker Compose (task 01.3; satisfies "Redis 7+").
- Node and pnpm: see "Node and pnpm (task 01.4a)" below.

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
  runners, uv `0.14.0` (pinned in `setup-uv`; 0.11.32 until 2026-12-23), Python from `apps/api/.python-version`
  (`3.13`, the exact patch is logged by every job), PostgreSQL from the `postgres:17` service
  image. The integration job fails unless `server_version_num >= 170000` and the encoding is
  `UTF8`, and records `version()` in the job summary.
- `postgres:17` is a floating major tag: runs pick up 17.x minor releases (security fixes)
  without a commit, at the cost of runs not being bit-for-bit repeatable. The probe makes
  the exact version of every run visible.
- **Verified** by [run 50702958575](https://github.com/sthefanoc/futverso/actions/runs/50702958575)
  on `staging` `ce5203e` (2026-12-21): PostgreSQL 17.12 (Debian 17.12-1.pgdg13+1,
  `server_version_num=170012`, `UTF8`), Python 3.13.14, uv 0.11.32. 111 tests passed with
  97.35% coverage. Earlier runs did not start because of an account billing block while the
  repository was private.
- The CI Python patch (3.13.14, provided by uv on the runner) differs from the local and
  container patch (3.13.18). `.python-version` pins only `3.13`; the drift is tracked in the
  development progress.

### Verified in Docker Compose (task 01.3)

Run locally on 2026-12-21 with Docker Engine 29.9.3 and Docker Compose v5.7.1:

| Component | Version / pin |
|---|---|
| PostgreSQL | 17.12 (Debian 17.12-1.pgdg13+1), `UTF8`; `postgres:17.12-trixie@sha256:1b1eb5b6a5814539681da4115da7c68dba070af277f94e0a771b05d3b2ff4b3a` |
| Redis | `redis:8.12.2@sha256:f0f308ce3b9a22a57e11df9e8d7fdfc48daf4351c3ca3d2c017a2fb0e9df071a` |
| API base image | `python:3.13.18-slim-trixie@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534` (Python 3.13.18) |
| uv (image build) | `ghcr.io/astral-sh/uv:0.11.32@sha256:df4cae8f3a96d175e2e5f992e597550000edbe78fdc2594d5cd8de1a217f504c` |
| hatchling | 1.33.0 |

The host integration suite and `make test-all` passed against this PostgreSQL 17.12 (see
[development progress](../development-progress.md)).

### uv 0.14.0 (2026-12-23)

uv moves from 0.11.32 to 0.14.0 in CI (`UV_VERSION` in `.github/workflows/api-ci.yml`) and in
the image build ([PR #6](https://github.com/sthefanoc/futverso/pull/6),
`ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f`).
Both pins must name the same version. The tables above record what was verified at the time
and keep 0.11.32. `uv.lock` did not change.

### Node and pnpm (task 01.4a)

- Node 26 LTS: `.nvmrc` = `26` and `engines.node` = `>=26 <27` in the root
  `package.json`; `engineStrict: true` makes pnpm refuse other majors. Used locally:
  Node 26.15.1. CI resolves a 26.x from `.nvmrc` and logs the exact version (26.13.1 in
  [run 50804811753](https://github.com/sthefanoc/futverso/actions/runs/50804811753)).
- pnpm 12.30.1, pinned in the root `packageManager` field with its SHA-512, which
  `pnpm/action-setup` reads in CI. Node 26 no longer bundles Corepack, so developers install
  pnpm with `npm install -g pnpm@12.30.1`.
- `pnpm-lock.yaml` is committed; `make setup-web` runs `pnpm install --frozen-lockfile`.
  `saveExact: true` and exact versions in every `package.json`.
- Supply-chain cooldown: `minimumReleaseAge: 10080` (7 days) in `pnpm-workspace.yaml`, so
  pnpm never resolves a version published less than a week ago; Dependabot uses the same
  7-day cooldown. A security fix younger than 7 days needs an explicit
  `minimumReleaseAgeExclude` entry.
- No dependency needs an install script (`pnpm ignored-builds`: none denied or awaiting
  approval); pnpm's default of not running them stays in place.
- Package versions are listed in [ADR-004](ADR-004-nextjs-react-typescript-frontend.md).

### Web image (task 01.4b)

| Component | Version / pin |
|---|---|
| Web base image (all stages) | `node:26.15.1-trixie-slim@sha256:a74d637856659a6f5bb7e8e815a0c9c0be1901711ae0d0279c1e8a53e8d0c27e` (Node 26.15.1) |
| pnpm (image build) | 12.30.1, installed with `npm install -g pnpm@12.30.1` |

- The image runs Node 26.15.1, the same patch as local development; CI's `web` and
  `web-e2e` jobs resolve a 26.x from `.nvmrc` (26.13.1 so far), so the CI host patch can
  trail the image. Pinning the CI patch is an open owner decision.
- Dependabot's `docker` ecosystem for `/apps/web` proposes minor and patch updates of the
  Node base and ignores majors: a Node major moves together with `.nvmrc`, `engines.node`
  and `@types/node`, manually.
- npm 11 warns that the pnpm package's install scripts are not covered by `allowScripts`
  when pnpm is installed in the image; pnpm works and nothing is blocked, so the warning
  is tracked as debt.

### Celery (task 01.5a)

Locked in `apps/api/uv.lock` on 2026-12-23 (`celery[redis]>=5.7.0`):

| Package | Version |
|---|---|
| celery | 5.7.0 |
| kombu | 5.7.0 (`redis` extra) |
| redis (redis-py) | 8.2.1 |
| billiard | 4.3.2 |
| vine | 5.1.0 |
| amqp | 5.4.2 (kombu dependency, unused with Redis) |
| click | 8.5.1 |
| celery-types (dev, type stubs) | 0.26.0 |

- Redis server: 8.12.2 in Docker Compose (pinned by digest above); the CI `integration`
  job uses the floating `redis:8` service image, like `postgres:17`, and records the exact
  `redis_version` in its summary.
- `celery-types` 0.26.0 covers the surface used here; Pyright strict passes on `src/` with
  no Celery-specific ignores. If the stubs fall behind Celery, isolate the untyped calls with
  narrowly scoped `# pyright: ignore[rule]` comments in `futverso/workers/` rather than
  loosening the configuration.

## Consequences

- Dependency upgrades are explicit lockfile changes, proposed weekly by Dependabot
  (`.github/dependabot.yml`, task 01.2) once that file is merged into the default branch,
  `staging`.
- The PostgreSQL 16 vs 17 gap is closed: CI runs on 17 (task 01.2) and so does Docker
  Compose (task 01.3).
- The hatchling build requirement is pinned in `pyproject.toml` (not in `uv.lock`); bump it
  manually.
- Node is pinned by major only (`.nvmrc` = `26`), so the patch can differ between machines
  and CI, as with Python. The 7-day cooldown also delays urgent security releases.

## References

- [docs/00-architecture.md §2 (ADR-011)](../00-architecture.md)
- [docs/01-setup.md](../01-setup.md), implementation step 1
