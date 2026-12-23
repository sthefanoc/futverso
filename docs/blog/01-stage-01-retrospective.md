---
title: "Closing the foundation: a full-stack smoke test and what Stage 01 taught us"
slug: stage-01-retrospective
date: 2026-12-23
tags: [docker-compose, ci, github-actions, retrospective, fastapi, nextjs]
summary: "The last Stage 01 task adds a compose-smoke CI job that starts the whole Futverso stack, workers included, and probes it end to end: readiness through the web proxy, the deployed commit, the migration head, a worker round trip, a Redis outage and data surviving a restart. Then a look back at the six pull requests that built the foundation."
status: draft
---

# Closing the foundation: a full-stack smoke test and what Stage 01 taught us

Stage 01 of Futverso had one job: a foundation that any developer can clone and run, with
a FastAPI API, a Next.js web app, PostgreSQL, Redis-backed Celery workers, tests and CI,
and no football data at all yet. Five tasks had already merged. Each one tested its own
piece: the API against a real PostgreSQL, the API image alone, the web image alone with an
unreachable API. Nothing yet started *everything together* in CI. This last task fills
that gap and closes the stage.

## The smoke test is a script, not a workflow

Every CI job in this repository runs a Make target that developers can run locally
([ADR-014](../adr/ADR-014-ci-pipeline-github-actions.md)). The new job follows the same
rule: `make compose-smoke` calls `scripts/compose-smoke.sh`, and the workflow step is a
single line. The script is plain bash with `set -euo pipefail`, checked with shellcheck,
and it does three things that matter more than any individual probe:

- **It runs in its own Compose project.** `docker compose -p futverso-smoke` gives the
  smoke stack its own containers, network and volumes. The script deletes them on every
  exit, so running it on a laptop never touches the `futverso` development database.
- **It always cleans up and always explains.** An `EXIT` trap dumps `ps --all` and every
  service log when a check fails, writes a results table (to `$GITHUB_STEP_SUMMARY` on
  Actions) and runs `down --volumes --remove-orphans`. A final `if: always()` step in
  the workflow repeats the teardown in case the job is cancelled mid-step.
- **Machine-specific overrides stay out of git.** The development sandbox needs a TLS
  build secret; it is passed with `COMPOSE_SMOKE_FILES=/path/to/override.yaml`. CI passes
  nothing.

## What it checks

After `docker compose --profile workers up --wait`, the script probes:

| Check | How |
|---|---|
| Homepage | `GET /` returns 200 and contains `lang="pt-BR"` |
| Readiness through the web proxy | `GET :3000/api/health/ready` is `200 {"status":"ready"}` |
| Liveness | `GET :8000/health/live` is 200 |
| Deployed commit | `/api/v1/version` through the proxy returns exactly `github.sha` |
| Migration head | `alembic_version` in PostgreSQL equals `alembic heads` from the image |
| Worker round trip | `python -m futverso.cli.worker_smoke` inside the worker container |
| Beat | a `"worker heartbeat"` JSON line appears (interval 5 s in the smoke stack) |
| Redis outage | Redis stopped for 3 s: readiness stays 200 on the API and through the proxy; after the restart another ping must succeed |
| Persistence | a sentinel row in a `compose_smoke` schema survives `down` (without `-v`) and `up --wait`; the schema is dropped afterwards |
| Secrets | the effective database password (read from `docker compose config`) appears in no service log |

The Redis outage is deliberately short. The worker's healthcheck runs every 60 s with
three retries, so a few seconds of outage tests reconnection without turning the worker
unhealthy, which would be a different (and intended) behaviour.

On the GitHub runner (Docker 28.0.4, Compose v2.38.2) the whole job took 87 s: 8 s of
image pulls, a 29 s cold build of both images, 15 s until every service was healthy, a
232 ms worker round trip and 16 s for the persistence `down`/`up` cycle. There is no
Docker layer cache: the `type=gha` backend needs the Actions runtime token through an
extra third-party action, and a 29 s cold build does not justify that yet.

## The bug only CI could find

The first CI run failed in one line:

```
container futverso-smoke-beat-1 has no healthcheck configured
```

The previous task had given the Celery beat `healthcheck: disable: true`. It has no
endpoint to ask, and the API image's HTTP `HEALTHCHECK`, which every container built from
that image inherits, had to go. Locally, with Compose v5.7.1, `up --wait` treats such a
container as ready once it runs. Compose v2.38.2 on the runner refuses it. So
`make dev-workers` would also have failed for anyone on that Compose version.

The fix is a real, if modest, check: `test -s /tmp/celerybeat-schedule`. Beat creates its
schedule store when it starts, so the check proves it got that far; the heartbeat proves
that it schedules. The lesson is the reason the job exists: two Compose versions read the
same file differently, and only running the full stack on a second machine showed it.

## What Stage 01 delivered

| Task | Pull request | What it added |
|---|---|---|
| 01.1 | [#3](https://github.com/sthefanoc/futverso/pull/3) | FastAPI app factory, settings, JSON logs with request IDs, Problem Details, async SQLAlchemy session, health and version endpoints, async Alembic baseline, OpenAPI artifact |
| 01.2 | [#4](https://github.com/sthefanoc/futverso/pull/4) | GitHub Actions CI (lock check, Ruff, Pyright, PostgreSQL 17 integration, migrations, secrets scan, audit) and Dependabot |
| 01.3 | [#5](https://github.com/sthefanoc/futverso/pull/5) | Non-root API image, Docker Compose stack, Make targets |
| 01.4a | [#7](https://github.com/sthefanoc/futverso/pull/7) | pnpm workspace, generated TypeScript client, Next.js app with a same-origin API proxy, Vitest and Playwright/axe |
| 01.4b | [#9](https://github.com/sthefanoc/futverso/pull/9) | Standalone, non-root web image and the Compose `web` service |
| 01.5a | [#12](https://github.com/sthefanoc/futverso/pull/12) | Celery 5.7 worker and single beat on Redis 8, smoke task, `workers` profile |
| 01.5b | [#13](https://github.com/sthefanoc/futverso/pull/13) | `compose-smoke` CI job, README clean-clone pass, Stage 01 closure |

CI grew with the code: five jobs after 01.2 (`quality`, `unit`, `integration`,
`secrets` and the `ci-ok` aggregator), six with the API image check, eight with the web
jobs, nine with the web image and ten with `compose-smoke`. `ci-ok` is still the single
check to require in branch protection. The API image is 231 MB and the web image 288 MB
on the runner, both dominated by their slim Debian and Node bases.

## Surprises along the way

- **`SQL_ASCII` databases.** A local PostgreSQL cluster created without an encoding made
  psycopg 3 return text as bytes. Compose and CI now initialize with `--encoding=UTF8`,
  and CI fails if the encoding is anything else.
- **A CI run with zero steps.** Every job of the CI pull request failed before starting:
  an account billing block on the then-private repository, not a workflow problem. Making
  the repository public removed it.
- **The sandbox is not the runner.** The development sandbox intercepts TLS and cannot
  pull from ghcr.io, so local image builds need an uncommitted override. CI is the
  reference environment, which is one more reason every check runs there.
- **Next.js rewrites bake in the API address.** `rewrites()` are resolved at build time,
  so the same-origin proxy became a Route Handler that reads `API_INTERNAL_URL` per
  request. One web image now serves any environment.
- **Compose versions disagree.** The beat healthcheck above.

## What is left

The consolidated debt list lives in
[development-progress.md](../development-progress.md). The items that matter most next:
least-privilege database roles and Redis AUTH/TLS before any deployed environment, finite
retries and a dead-letter table for Celery tasks with the Stage 03 jobs model, and three
owner decisions: requiring `ci-ok` in branch protection (plus CodeQL), aligning uv across
the image, CI and ADR-011, and pinning exact Python and Node patch versions.

Stage 02 starts the football domain: competitions, seasons, rulesets and clubs first,
modeled so that no season is assumed to look like a 38-round league.

Earlier Stage 01 posts:
[FastAPI foundation](01-fastapi-foundation.md),
[CI pipeline](01-ci-pipeline.md),
[Docker Compose stack](01-docker-compose-local-stack.md),
[Next.js web foundation](01-nextjs-web-foundation.md),
[web container](01-web-container-compose.md) and
[Celery workers](01-celery-workers.md).
