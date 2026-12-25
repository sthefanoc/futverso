# ADR-015: Container images and the Docker Compose local stack

- Status: Accepted
- Date: 2026-12-21

## Note (03.8c): HTTP harness defaults

The `api` service passes `INGEST_HTTP_BASE_URL`, `INGEST_HTTP_ALLOWED_HOSTS` and
`INGEST_HTTP_API_KEY` through with blank defaults (blank reads as unset: the harness is off)
and `INGEST_HTTP_MIN_INTERVAL_SECONDS` with the settings default `1.0`. Until 03.8c they
defaulted to the fictional feed's plain-`http` URL, which settings validation refuses
outside `local` and `test`, so the API did not start with `APP_ENV=staging`. The fictional
values are now passed per command, only where the feed is used: `make ingest-backfill` and
the compose smoke test run `docker compose exec -e ...`, with the key handed over through
the environment (read from the `fictional-feed` service, never on the command line). The
smoke step "api settings outside local" loads the settings with `APP_ENV=staging` and
checks that the defaults stay blank with and without a `.env` file.

## Context

Stage 01 (docs/01-setup.md, step 3) asks for a Compose stack with the API, PostgreSQL and
Redis, a one-shot migration, healthchecks, persistent volumes and non-root containers, with
no `create_all` at startup. ADR-002 keeps a single modular monolith and one PostgreSQL;
ADR-011 requires reproducible builds. The image must work for local development now and be
a sound basis for later deployments.

## Decision

- **Base image:** `python:3.13.18-slim-trixie` (Debian), not Alpine: psycopg-binary,
  uvloop and pydantic-core ship manylinux (glibc) wheels, so Alpine would mean compiling or
  musl-specific wheels.
- **Build:** multi-stage with uv (`ghcr.io/astral-sh/uv:0.14.0`). The builder installs
  locked runtime dependencies (`uv sync --locked --no-dev`) in a cached layer, then the
  project non-editable. The runtime stage copies only `/app/.venv`, `alembic.ini` and
  `migrations/`: no uv, compilers, tests or dev tools.
- **User:** numeric non-root `10001:10001`; application files are root-owned and read-only.
- **Pins:** every base and service image is pinned by tag and index digest, written as
  literal `FROM`/`image:` references so Dependabot can update them. Dependabot ignores
  major updates of `postgres` and `redis` and minor/major updates of the `python` base
  (`requires-python` is `>=3.13,<3.14`); those upgrades are manual.
  (python, uv, `postgres:17.12-trixie`, `redis:8.12.2`). Dependabot's `docker` and
  `docker-compose` ecosystems propose updates. CI keeps `postgres:17` floating on purpose
  (ADR-014); Compose pins it.
- **Image build:** the `api` and `web` services declare `build`; `migrate` reuses
  `futverso-api:local` with `pull_policy: never`.
- **Migrations:** run by a one-shot `migrate` service from the same image
  (`alembic upgrade head`); the API waits for it to complete successfully. The API never
  migrates at startup.
- **Configuration:** Compose reads the root `.env` for interpolation only and never uses
  `env_file`, so host-oriented URLs cannot leak into containers. Every variable has a
  default; ports bind to `127.0.0.1`.
- **Redis:** Redis 8 (8.12.2), the Celery broker and result backend since task 01.5a;
  the API itself does not use it. The owner confirmed Redis 8 over Valkey (Redis 8 is available under AGPLv3 in
  addition to RSALv2/SSPL).
- **Web image (task 01.4b):** `apps/web/Dockerfile`, built from the repository root
  (the app needs the workspace package `@futverso/api-client` and the root
  `pnpm-lock.yaml`) with a per-Dockerfile allowlist `apps/web/Dockerfile.dockerignore`.
  Stages: `deps` (pnpm 12.30.1, `pnpm install --frozen-lockfile --filter @futverso/web...`
  with a BuildKit cache for the store), `build` (`next build` with `output: 'standalone'`),
  `runtime` (`node:26.15.1-trixie-slim` by digest, `.next/standalone` plus `.next/static`,
  `node apps/web/server.js`). Same user policy as the API (`10001:10001`); the healthcheck
  calls `/` with Node's built-in `fetch`. `API_INTERNAL_URL` is a runtime variable read per
  request (Compose: `http://api:8000`), never a build argument, so one image serves any
  environment. The `web` service waits for the API to be healthy and publishes
  `127.0.0.1:${WEB_PORT:-3000}`. `GIT_COMMIT_SHA` only sets the OCI revision label.
- **Tests:** run on the host against the Compose PostgreSQL on a loopback port, as CI does
  with its service container. The runtime image has no dev dependencies by design, and
  pytest-socket keeps allowing loopback hosts only.
- **CI:** the `container` job lints the Dockerfile (hadolint), validates `compose.yaml` and
  builds the image with non-root, import, migrations and commit checks. The
  `web-container` job lints and builds the web image and smoke-tests it alone (healthy,
  `/` in pt-BR, the `/api` proxy answers 502 Problem Details with the API unreachable).
  The `compose-smoke` job (task 01.5b) starts the whole stack, workers included, and
  probes it end to end (see below).
- **Worker and beat (task 01.5a):** two services under the optional profile `workers`
  (`make dev-workers`; `make dev` is unchanged). Both reuse `futverso-api:local`
  (`pull_policy: never`, no `build`), get `REDIS_URL=redis://redis:6379/0` and a
  `DATABASE_URL` (required by Settings, unused by tasks so far), and wait for Redis to be
  healthy. The image's HTTP `HEALTHCHECK` is inherited by every container built from it,
  so it is replaced: `worker` runs `celery inspect ping` against its own node name
  (`worker@<hostname>`, interval 60 s, `start_interval` 2 s) and `beat` checks that its
  schedule store exists (`test -s /tmp/celerybeat-schedule`). Task 01.5b replaced the
  original `disable: true`, because Compose v2.38 (GitHub runners) fails `up --wait` on a
  container whose healthcheck is disabled. `worker` uses the prefork pool with concurrency 1 and a 30 s warm-shutdown grace
  period. Exactly one `beat` runs (ADR-005); its schedule file is `/tmp/celerybeat-schedule`
  because `/app` is read-only for uid 10001. `make down` and `make clean-volumes` include
  the profile so the worker and beat stop too.
- **Full-stack smoke (task 01.5b):** `make compose-smoke` runs `scripts/compose-smoke.sh`
  against a throwaway Compose project named `futverso-smoke` (never the `futverso`
  development project), with the `workers` profile and `WORKER_HEARTBEAT_SECONDS=5`. It
  checks the homepage, readiness and version through the web proxy, the migration head,
  a worker ping, the beat heartbeat, readiness during a short Redis outage and worker
  recovery afterwards, data persistence across `down`/`up`, and the absence of the default
  password from the logs; then it always deletes the project's containers, networks and
  volumes. Machine-local overrides (for example a TLS build secret) are passed with
  `COMPOSE_SMOKE_FILES`, so nothing environment-specific is committed. CI runs the same
  target (ADR-014).

## Consequences

- Images are reproducible from the lockfile and digests; base-image updates are explicit
  Dependabot PRs.
- The image is 231 MB as reported by the CI runner since task 01.5a (206 MB before Celery
  and its dependencies; mostly the Debian slim base); acceptable
  for now, revisit with a distroless or smaller base if deployment size matters. The web
  image is 288 MB on the CI runner (408 MB in the local containerd store, which counts
  compressed content plus unpacked layers), mostly the Node base; the
  application adds about 37 MB (`/app`), including a 19 MB `sharp`/libvips binary that
  Next.js traces but this app does not use (no `next/image` optimisation yet).
- The local PostgreSQL role is the image superuser. Staging and production need separate,
  least-privilege application and migration roles (`MIGRATION_DATABASE_URL`).
- Redis has no password and is reachable on loopback only, acceptable for local
  development.
- A PostgreSQL major upgrade (for example 17 to 18) cannot reuse the existing data volume:
  dump with `docker compose exec postgres pg_dumpall -U futverso > backup.sql`, change the
  image, recreate the volume (`make clean-volumes CONFIRM=yes`), start the stack and
  restore with `docker compose exec -T postgres psql -U futverso -d postgres < backup.sql`.
  PostgreSQL 18 images also expect a different data path
  (`/var/lib/postgresql/<major>/docker`), so the volume mount changes with it.
- Builds behind a TLS-intercepting proxy can pass an extra CA as the optional BuildKit
  secret `build_ca`, which never lands in a layer.

## References

- [docs/00-architecture.md §2, §4, §7](../00-architecture.md)
- [docs/01-setup.md](../01-setup.md), steps 3 and 5
- [ADR-002](ADR-002-modular-monolith-monorepo-postgresql.md),
  [ADR-011](ADR-011-reproducible-builds-and-runtime-versions.md),
  [ADR-014](ADR-014-ci-pipeline-github-actions.md)
