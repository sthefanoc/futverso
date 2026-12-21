---
title: "One command, real dependencies: a Docker Compose stack for a FastAPI monolith"
slug: docker-compose-local-stack
date: 2026-12-21
tags: [docker, docker-compose, postgresql, uv, security]
summary: "How Futverso packages its FastAPI API into a small, non-root, digest-pinned image with uv, runs migrations as a one-shot Compose service, and brings up PostgreSQL 17 and Redis 8 with `make dev`, with the checks and real results that back each claim."
status: draft
---

# One command, real dependencies: a Docker Compose stack for a FastAPI monolith

## Context

Futverso is a football analytics, simulation and games platform built as a modular
monolith: one FastAPI service, one PostgreSQL database, and Redis/Celery for background
work later. Task 01.1 created the API, task 01.2 added CI that runs the test suite against
a real PostgreSQL 17 service container. Developers, however, still had to install and
configure PostgreSQL themselves to run the API locally.

Task 01.3 closes that gap: a container image for the API and a Docker Compose stack that
anyone can start with one command, with the same database version CI uses.

## Problem

The specification (Stage 01, step 3) asks for a Compose stack with the API, PostgreSQL and
Redis, a one-shot migration, healthchecks, persistent volumes and non-root containers, and
explicitly no `create_all` at startup. The acceptance criteria are concrete: from a clean
clone, the documented commands bring the stack up; migrations reach head on an empty
database; data survives a restart; and readiness fails in a controlled way when the
database is gone while liveness stays up.

Some constraints came from earlier decisions:

- Builds must be reproducible (ADR-011): locked dependencies, pinned runtime versions.
- Settings come only from the process environment; the API never reads `.env` itself.
- Tests block outbound network access and allow only loopback database hosts.

## Alternatives considered

**Alpine vs Debian slim.** Alpine images are smaller, but psycopg-binary, uvloop and
pydantic-core publish manylinux (glibc) wheels. On musl they would need compilation or
different wheels, which costs build time and reproducibility. We chose
`python:3.13.18-slim-trixie`.

**Editable vs non-editable install.** An editable install keeps a link to the source tree,
which the runtime image should not need. The image installs the project non-editable into
`/app/.venv`. That exposed a latent bug: the OpenAPI exporter derived its default output
path from its own file location, which in a non-editable install points into the virtual
environment. It now requires `--output` unless it runs from a source checkout.

**Migrations on startup vs a one-shot job.** Running `alembic upgrade head` inside the API
process is convenient but couples schema changes to every replica's start. A separate
one-shot `migrate` service, which the API waits for, matches how a deployment would run a
single migration job before rolling out.

**Tests inside Compose vs on the host.** A test container would need dev dependencies in
an image built without them, and pytest-socket would have to allow the `postgres` service
hostname. Running the tests on the host against the Compose database on `127.0.0.1` keeps
the image lean, needs no change to the socket policy and mirrors CI, where the service
container is also reached on loopback.

**Redis now or later.** Nothing uses Redis until Celery arrives in task 01.5, but the
specification lists it in this step and including it now means 01.5 only adds workers. We
pinned Redis 8.12.2; the owner confirmed Redis 8 (available under AGPLv3 as well as
RSALv2/SSPL) over Valkey.

## Implementation

### The image

The Dockerfile has a builder and a runtime stage. Both use the same base, pinned by tag and
index digest, and uv comes from its official image, also pinned:

```dockerfile
FROM ghcr.io/astral-sh/uv:0.11.32@sha256:df4cae8f3a96d175e2e5f992e597550000edbe78fdc2594d5cd8de1a217f504c AS uv

FROM python:3.13.18-slim-trixie@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534 AS builder
```

The base reference is repeated in the runtime stage instead of being shared through an
`ARG`: Dependabot updates literal `FROM` lines, and the first draft's `ARG` indirection
would have hidden the image from it (found in code review).

Dependencies and the project are installed in two layers, so a code change does not
reinstall third-party packages:

```dockerfile
# Layer 1: third-party dependencies only, cached until uv.lock or pyproject.toml change.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=secret,id=build_ca,required=false \
    if [ -f /run/secrets/build_ca ]; then export SSL_CERT_FILE=/run/secrets/build_ca; fi \
    && uv sync --locked --no-dev --no-install-project

# Layer 2: the project itself, installed non-editable (no source tree at runtime).
COPY pyproject.toml uv.lock README.md ./
COPY src/ src/
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=secret,id=build_ca,required=false \
    if [ -f /run/secrets/build_ca ]; then export SSL_CERT_FILE=/run/secrets/build_ca; fi \
    && uv sync --locked --no-dev --no-editable
```

The optional `build_ca` secret exists for builds behind a TLS-intercepting proxy, which is
exactly the environment this task was built in. A BuildKit secret is mounted only for the
duration of the `RUN` step, so the certificate never ends up in a layer.

The runtime stage copies the virtual environment, `alembic.ini` and `migrations/` and
nothing else. It runs as a numeric non-root user, so a runtime can enforce
`runAsNonRoot`, and the application files stay owned by root:

```dockerfile
RUN groupadd --system --gid 10001 futverso \
    && useradd --system --uid 10001 --gid 10001 --no-create-home \
        --home-dir /nonexistent --shell /usr/sbin/nologin futverso
...
ARG GIT_COMMIT_SHA=
ENV GIT_COMMIT_SHA=${GIT_COMMIT_SHA}
...
USER 10001:10001

HEALTHCHECK --interval=10s --timeout=3s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=2)"]
```

`GIT_COMMIT_SHA` is declared late so a new commit does not invalidate the dependency
layers, and `/api/v1/version` reports the commit the image was built from. The healthcheck
uses the standard library because the image has no curl.

A `.dockerignore` allowlist keeps the build context to `pyproject.toml`, `uv.lock`,
`README.md`, `src/`, `alembic.ini` and `migrations/`. The context is `apps/api`, so the
root `.env` can never be sent to the daemon.

To make the build reproducible end to end, the build backend is now pinned too
(`hatchling==1.33.0`): `uv.lock` locks dependencies but not build requirements.

### The stack

`compose.yaml` defines `postgres`, `redis`, `migrate` and `api`. Two choices matter most.

First, the PostgreSQL healthcheck uses TCP:

```yaml
    healthcheck:
      # TCP on purpose: during first-time initialization the entrypoint runs a temporary
      # server that listens only on the Unix socket, which would report ready too early.
      test: ["CMD-SHELL", "pg_isready -h 127.0.0.1 -U \"$${POSTGRES_USER}\" -d \"$${POSTGRES_DB}\""]
```

Without `-h`, `pg_isready` can succeed against the temporary server the image starts to run
init scripts, and `migrate` would then race the real server start.

Second, the containers never load `.env`. Compose reads it for interpolation, but the
services get explicit environments, and the database URL is built for the internal network:

```yaml
x-database-url: &database-url "postgresql+psycopg://${POSTGRES_USER:-futverso}:${POSTGRES_PASSWORD:-change-me}@postgres:5432/${POSTGRES_DB:-futverso}"
```

The developer's `.env` holds host-oriented URLs (`localhost:5432` in `.env.example`, or
`127.0.0.1:5432` as the README suggests for tests) for running Alembic and tests from the
host. With `env_file: .env` those would override the container URL and the
API would try to reach PostgreSQL on its own loopback.

Only the `api` service declares `build`; `migrate` reuses the same `futverso-api:local`
image with `pull_policy: never`, so the image is built once per `make dev` and Compose never
tries to pull a local-only tag from a registry.

The ordering is expressed with conditions rather than sleeps:

```yaml
  api:
    depends_on:
      postgres:
        condition: service_healthy
      migrate:
        condition: service_completed_successfully
```

Every published port binds to `127.0.0.1`, because Docker-published ports bypass host
firewalls, and every variable has a default, so `docker compose config` works without a
`.env` (CI relies on that).

### The Makefile

The new targets wrap Compose. The commit is scoped to Compose commands, so host processes
and tests never inherit it:

```make
GIT_COMMIT_SHA ?= $(shell git rev-parse HEAD 2>/dev/null)
COMPOSE := GIT_COMMIT_SHA=$(GIT_COMMIT_SHA) docker compose

dev: ## Build and start the Docker Compose stack (postgres, redis, migrate, api) and wait for health
	$(COMPOSE) up --detach --build --wait --wait-timeout 120
```

`make down` keeps the volumes. Deleting data takes an explicit confirmation:

```make
clean-volumes: ## DESTRUCTIVE: delete the Compose data volumes (requires CONFIRM=yes)
	@if [ "$(CONFIRM)" != "yes" ]; then \
		echo "this deletes the futverso_postgres-data and futverso_redis-data volumes; re-run with CONFIRM=yes" >&2; \
		exit 1; \
	fi
	$(COMPOSE) down --volumes --remove-orphans
```

`make seed-demo` exists because the specification lists it, but it only prints that there
is no demo data before the domain model (Stage 02) and licensed fixtures (Stage 03).
Inventing football data to fill it would contradict the project's data-rights rules.

### CI

A new `container` job lints the Dockerfile with hadolint, validates `compose.yaml`, builds
the image and checks that it runs as a non-root user, imports the package, sees the
migrations and has the commit baked in. `ci-ok` now requires it. The full
`docker compose up` smoke test is planned for task 01.5. Dependabot gained the `docker`
and `docker-compose` ecosystems, so the digest pins do not rot. Major versions of PostgreSQL
and Redis, and minor or major versions of the Python base, are ignored there: a new
PostgreSQL major cannot open an older data directory, and CI does not start the Compose
stack yet, so such an update could pass CI and still break every developer's volume.

## Tests and results

All of these ran locally on 2026-12-21 with Docker Engine 29.9.3 and Docker Compose
v5.7.1. The sandbox could not download image blobs from `ghcr.io` and re-terminates TLS, so
the local builds used an uncommitted Compose override that substituted an equivalent
uv 0.11.32 binary for the uv stage and passed the proxy CA as the `build_ca` secret. The
committed Dockerfile is built unmodified by the GitHub `container` job.

- `cp .env.example .env && make dev`: exit 0 in 15 s with a warm build cache; `api`,
  `postgres` and `redis` healthy, `migrate` exited 0.
- `/health/live` 200, `/health/ready` 200, and `/api/v1/version` returned
  `{"service":"futverso-api","version":"0.1.0","commit":"404e996d8edb7dc5e8103502e167dcf7a8364cf1"}`,
  matching `git rev-parse HEAD` at that point.
- `alembic_version` held `068eed79570d` (the baseline), and the server reported
  `PostgreSQL 17.12 (Debian 17.12-1.pgdg13+1)` with `UTF8`, the same version the CI run on
  `staging` used.
- A sentinel row survived `make down` followed by `make dev`.
- With `postgres` stopped, `/health/ready` returned 503 `{"status":"not_ready"}` in 0.015 s
  while `/health/live` stayed 200; after `docker compose start postgres` readiness returned
  200 again.
- `docker compose exec api id` printed `uid=10001(futverso) gid=10001(futverso)`. The image
  is 298 MB in the sandbox's containerd image store and 206 MB as reported by the CI runner,
  and `docker history --no-trunc` contains no password, proxy, secret or certificate
  strings.
- From the host against the Compose database: `make migrate-check` reported no new upgrade
  operations; `FUTVERSO_REQUIRE_DB=1 make test-integration` passed 10 tests with none
  skipped; `make test-all` passed 113 tests with 97.40% coverage.
- A `migrate` run with a wrong password exited 1 with
  `password authentication failed for user "futverso"`, and the password did not appear in
  the output.
- hadolint, actionlint (with shellcheck), zizmor and the Dependabot schema check reported
  no findings.

On GitHub, the pull request run
([run 50705470778](https://github.com/sthefanoc/futverso/actions/runs/50705470778), after the review fixes) passed
all six jobs, including the new `container` job (19 s: hadolint, `compose config`, image
build from `ghcr.io` and the image checks, annotated `uid=10001, size=206 MB`). The
integration job again reported PostgreSQL 17.12 and 113 tests passed with 97.40% coverage.

## Trade-offs and limitations

- **Image size.** 206 MB on the CI runner, most of it the Debian slim base. A distroless
  base would be smaller, at the cost of debuggability; not worth it before deployment work.
- **Superuser in development.** The Compose database role is the image superuser. Staging
  and production will need separate application and migration roles.
- **Two PostgreSQL pins.** CI floats on `postgres:17` for automatic security minors;
  Compose pins `17.12` by digest and waits for Dependabot. They can differ for a while.
- **Commit accuracy.** The image records `HEAD` at build time, not uncommitted changes.
- **Python patch drift.** The image and the sandbox use Python 3.13.18; the CI runner got
  3.13.14 from uv because `.python-version` pins only the minor version.

## Lessons learned

- **Health checks can lie during initialization.** A socket-based `pg_isready` passes
  against PostgreSQL's temporary init server; checking over TCP waits for the real one.
- **Configuration files are an interface.** Keeping `.env` out of the containers avoided a
  subtle failure where host URLs would have reached the API.
- **Packaging finds bugs tests miss.** The exporter's path assumption only broke in a
  non-editable install.
- **Design for hostile networks.** An optional BuildKit secret made the build work behind a
  TLS-intercepting proxy without weakening the image.

## Next steps

- Task 01.4: the Next.js web app and a TypeScript client generated from
  `apps/api/openapi.json`, added to Compose and CI.
- Task 01.5: Celery worker and beat, a `docker compose up` smoke test in CI and the
  Stage 01 closure.
