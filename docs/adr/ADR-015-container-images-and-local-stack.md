# ADR-015: Container images and the Docker Compose local stack

- Status: Accepted
- Date: 2026-12-21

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
- **Build:** multi-stage with uv (`ghcr.io/astral-sh/uv:0.11.32`). The builder installs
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
- **Image build:** only the `api` service declares `build`; `migrate` reuses
  `futverso-api:local` with `pull_policy: never`.
- **Migrations:** run by a one-shot `migrate` service from the same image
  (`alembic upgrade head`); the API waits for it to complete successfully. The API never
  migrates at startup.
- **Configuration:** Compose reads the root `.env` for interpolation only and never uses
  `env_file`, so host-oriented URLs cannot leak into containers. Every variable has a
  default; ports bind to `127.0.0.1`.
- **Redis:** Redis 8 (8.12.2) is included now, healthchecked but unused by the API until
  task 01.5. The owner confirmed Redis 8 over Valkey (Redis 8 is available under AGPLv3 in
  addition to RSALv2/SSPL).
- **Tests:** run on the host against the Compose PostgreSQL on a loopback port, as CI does
  with its service container. The runtime image has no dev dependencies by design, and
  pytest-socket keeps allowing loopback hosts only.
- **CI:** the `container` job lints the Dockerfile (hadolint), validates `compose.yaml` and
  builds the image with non-root, import, migrations and commit checks. The full
  `docker compose up` smoke test belongs to task 01.5.

## Consequences

- Images are reproducible from the lockfile and digests; base-image updates are explicit
  Dependabot PRs.
- The image is 206 MB as reported by the CI runner (mostly the Debian slim base); acceptable
  for now, revisit with a distroless or smaller base if deployment size matters.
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
