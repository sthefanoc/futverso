# Futverso

Plataforma de análise, simulação e jogos de futebol brasileiro.

A documentação técnica está na pasta `docs/`.

## Overview

Futverso is a modular football analytics, simulation, gaming and fantasy platform. It is
built as a modular monolith in a monorepo: a FastAPI backend backed by PostgreSQL and a
Next.js frontend, with Celery workers (Redis broker) for background jobs.

> Status: Stage 01 (project foundation) is complete, and Stage 02 (domain modeling) is
> complete. The backend API (`apps/api`), its CI, a Docker
> Compose local stack, the web app (`apps/web`, which shows the API status) and an optional
> Celery worker and beat exist; `make dev` starts the API and the web app together,
> `make dev-workers` adds the worker and beat, and `make compose-smoke` checks the whole
> stack end to end. Stage 02 added the catalog, matches, provenance and point adjustments,
> a read-only API and an admin CLI; `make seed-demo` loads a fictional demo dataset
> ([data model](docs/data-model.md)). No real football data is stored until the Stage 03
> licence gate. See [development progress](docs/development-progress.md).

## Prerequisites

- Python 3.13 (pinned in `apps/api/.python-version`; uv can install it for you).
- [uv](https://docs.astral.sh/uv/) 0.11 or newer.
- PostgreSQL 17 (target version). PostgreSQL 16 is known to work locally. Create the
  cluster or database with UTF-8 encoding (for example `initdb -E UTF8` or
  `createdb -E UTF8 -T template0 ...`); `SQL_ASCII` databases are not supported because
  psycopg 3 then returns text as bytes.
- GNU Make.
- For the web app: Node 26 (`.nvmrc`) and pnpm 12.30.1 (`npm install -g pnpm@12.30.1`;
  Node 26 no longer ships Corepack). pnpm refuses other Node majors.
- For the containerized stack: Docker Engine with the Compose v2 plugin. Tested with
  Docker Engine 29.9.3 and Docker Compose 5.7.1; the healthchecks use `start_interval`,
  which needs Docker Engine 25 or newer.

## Quick start with Docker

```bash
cp .env.example .env        # placeholders work as is
make dev                    # build the images, start postgres 17, redis 8, migrate, api, web
# browse http://localhost:3000 for the web app (it shows the API status)
curl -i http://127.0.0.1:3000/api/health/ready  # the same probe, through the web proxy
curl -i http://127.0.0.1:8000/health/ready
curl -i http://127.0.0.1:8000/api/v1/version   # "commit" is the HEAD the image was built from
make logs SERVICE=api       # JSON logs
make down                   # stop; data volumes are kept
```

`make dev` waits until every service is healthy and the one-shot `migrate` container has
applied `alembic upgrade head`. Ports are published on `127.0.0.1` only: web 3000, API
8000, PostgreSQL 5432 and Redis 6379 (override with `WEB_PORT`, `API_PORT`,
`POSTGRES_PORT`, `REDIS_PORT`). The web container reaches the API at `http://api:8000`
over the Compose network and starts only once the API is healthy.
Redis is the Celery broker; the API does not use it. Compose reads `.env` for
interpolation only; the containers build their own database URL with the host `postgres`.

### Workers (optional)

The Celery worker and beat ([ADR-005](docs/adr/ADR-005-redis-celery-jobs-single-beat.md))
belong to the Compose profile `workers`, so `make dev` does not start them:

```bash
make dev-workers            # everything from make dev, plus worker and beat
make worker-smoke           # send futverso.system.ping and wait: prints task_id and round_trip_ms
make logs SERVICE=worker    # JSON logs; a "worker heartbeat" line every WORKER_HEARTBEAT_SECONDS
make down                   # stops the worker and beat too
```

The fictional HTTP feed ([ADR-028](docs/adr/ADR-028-http-provider-harness-and-backfill.md))
is in the Compose profile `fictional-feed`: `make ingest-backfill` starts it. It is reachable
only on the Compose network as `feed.futverso.example` (no published port). The `api`
service has no `INGEST_HTTP_*` defaults (blank: the harness is off, so the API also starts
with `APP_ENV=staging`); `make ingest-backfill` passes the feed's URL, host and key to its
own command only, reading the key (`FICTIONAL_FEED_API_KEY`, default `fictional-key`) back
from the feed container.

Beat sends `futverso.system.heartbeat` every `WORKER_HEARTBEAT_SECONDS` (default 300; set
`WORKER_HEARTBEAT_SECONDS=5` in `.env` to see it quickly). Run exactly one beat. The API's
readiness does not depend on Redis: with Redis down, `/health/ready` stays 200 and the
worker reconnects when Redis returns.

The worker also runs the scheduled ingestion sync, `futverso.ingestion.sync_scope`
([ADR-027](docs/adr/ADR-027-scheduled-ingestion-jobs.md)): it stages and reconciles one
scope of a synthetic source (never publishing), retries transient failures at most
`INGEST_SYNC_MAX_RETRIES` times, and records every message in `job_run` (`dead` is the
dead letter). The schedule is off by default. Trigger one job by hand, or turn the demo
schedule on in `.env` after `make seed-demo` (see `.env.example`):

```bash
make ingest-job INGEST_ARGS="--source futverso-demo --season-ref 2032 --file futverso-demo-feed-2032.csv"
# prints {"task_id", "job_id", "status", "attempts", "error_code", "run", "reconciliation", ...}

# .env: one beat entry per scope, every INGEST_SYNC_INTERVAL_SECONDS (default 900)
INGEST_SCHEDULE_ENABLED=true
INGEST_SYNC_SCOPES=[{"source":"futverso-demo","season_ref":"2032","file":"futverso-demo-feed-2032.csv"}]
```

`ingest report` lists the scope's last five jobs (`jobs`) and who started the latest run
(`run.created_by`, `worker:ingest-schedule` for scheduled jobs).

### Tests against the Compose database

The PostgreSQL container also creates `futverso_test` on first start. Run the tests on the
host against it (pytest only allows loopback hosts):

```bash
# in .env
DATABASE_URL=postgresql+psycopg://futverso:change-me@127.0.0.1:5432/futverso
TEST_DATABASE_URL=postgresql+psycopg://futverso:change-me@127.0.0.1:5432/futverso_test
TEST_REDIS_URL=redis://127.0.0.1:6379/15
```

```bash
make migrate-check
make test-integration
make test-all
```

### Cleaning volumes

Data lives in the named volumes `futverso_postgres-data` and `futverso_redis-data`, which
`make down` keeps. Deleting them is explicit only:

```bash
make clean-volumes CONFIRM=yes
```

### Upgrading PostgreSQL to a new major version

Dependabot only proposes minor and patch updates for the Compose images. A new PostgreSQL
major cannot open the old data volume, so upgrade manually with a dump and restore:

```bash
docker compose exec postgres pg_dumpall -U futverso > backup.sql
# change the postgres image in compose.yaml (and its data path if the image requires it)
make clean-volumes CONFIRM=yes
make dev
docker compose exec -T postgres psql -U futverso -d postgres < backup.sql
```

### Troubleshooting

- **Port already in use:** set `WEB_PORT`, `POSTGRES_PORT`, `REDIS_PORT` or `API_PORT` in
  `.env` and update the host URLs (`DATABASE_URL`, `TEST_DATABASE_URL`) to the new
  PostgreSQL port.
- **`make dev-web` fails with port 3000 in use:** the web container already serves it.
  Run `docker compose stop web`, or `make dev-web WEB_PORT=3001`.
- **The web page says "Não foi possível contatar a API" in Compose:** the API container is
  down or restarting; `make ps` and `make logs SERVICE=api`.
- **`database "futverso_test" does not exist`:** the init script only runs on an empty
  volume. Run `docker compose exec postgres createdb -U futverso -E UTF8 futverso_test`.
- **`make dev` fails on `migrate`:** read `make logs SERVICE=migrate`. A volume created with
  other `POSTGRES_*` values keeps its original password; fix `.env` or clean the volumes.
- **`Cannot connect to the Docker daemon`:** start Docker Engine.
- **`/health/ready` returns 503:** PostgreSQL is down or unreachable; liveness stays 200.
  `make ps` shows the service health.
- **Building behind a TLS-intercepting proxy:** see
  [apps/api/README.md](apps/api/README.md#container-image) and
  [apps/web/README.md](apps/web/README.md#container-image) (optional `build_ca` secret).
- **`worker` stays unhealthy:** `make logs SERVICE=worker`. It cannot reach Redis
  (`Cannot connect to redis://...`) or Settings failed. Its healthcheck is
  `celery inspect ping`, not the API's HTTP check that the image declares.
- **An ingestion job is `dead` with `UNKNOWN_SOURCE`:** the source is not in the database
  yet. Run `make seed-demo` (or the Compose equivalent) first, then trigger the job again;
  dead jobs are never retried on their own.
- **An HTTP sync or `ingest backfill --http` fails with `HTTP_NOT_CONFIGURED` or
  `SOURCE_UNAUTHORIZED`:** set
  `INGEST_HTTP_BASE_URL` and `INGEST_HTTP_ALLOWED_HOSTS` (`.example` hosts only before the
  licence gate), and check that `INGEST_HTTP_API_KEY` matches the feed's key. In Compose,
  use `make ingest-backfill` (a plain `docker compose exec api ... ingest backfill --http`
  has no feed settings). Neither the
  key nor the URL is ever printed, so compare the values in your environment.
- **Worker logs `Connection to broker lost`:** Redis stopped or restarted; the worker
  retries and resumes on its own (`make ps`, `make logs SERVICE=redis`).
- **The reported commit is stale:** the image records `HEAD` at build time, not uncommitted
  changes; outside a git checkout it reports `unknown`.

## Web app

`make dev` already runs the web app in a container. For hot reload, run it on the host
instead (stop the container first, or use another port). It talks to the API through its
own `/api/*` proxy, so start the API first (`make dev` or `make dev-api`).

```bash
make setup-web              # pnpm install --frozen-lockfile
make dev-web                # http://localhost:3000, proxies to http://127.0.0.1:8000
make build-web start-web    # production build and server
make dev-web API_INTERNAL_URL=http://127.0.0.1:8001 WEB_PORT=3001   # other ports
```

`API_INTERNAL_URL` is read when each request is proxied, not at build time. Make does not
read it from `.env`: pass it as a variable as above. See
[apps/web/README.md](apps/web/README.md) and
[packages/api-client/README.md](packages/api-client/README.md).

### Web troubleshooting

- **`ERR_PNPM_UNSUPPORTED_ENGINE`:** switch to Node 26 (`nvm use`).
- **`pnpm: command not found`:** `npm install -g pnpm@12.30.1`.
- **The status page says "Não foi possível contatar a API":** the API is not running on
  `API_INTERNAL_URL`; `curl http://127.0.0.1:8000/health/ready` to check.
- **TLS errors from pnpm or Playwright behind a corporate proxy:** export
  `NODE_EXTRA_CA_CERTS=/path/to/proxy-ca.pem`.
- **`make e2e-web` cannot find a browser:** run
  `pnpm --filter @futverso/web exec playwright install chromium`, or point
  `PW_CHROMIUM_EXECUTABLE` at an installed Chromium.
- **`make client-check` fails:** `apps/api/openapi.json` changed; run `make client` and
  commit `packages/api-client/src/schema.gen.ts`.

## Quick start without Docker

```bash
cp .env.example .env        # then edit DATABASE_URL to point at your PostgreSQL
make setup-api              # uv sync --locked inside apps/api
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
| `make setup` | `setup-api` (`uv sync --locked`) and `setup-web` (`pnpm install --frozen-lockfile`). |
| `make lock-check` | Fail if `apps/api/uv.lock` is out of sync with `pyproject.toml` (`uv lock --check`). |
| `make lint` | `lint-api` (`ruff check`, `ruff format --check`, `pyright` strict for `src/`) and `lint-web` (ESLint, Prettier check, `tsc`). |
| `make format` | `format-api` (Ruff) and `format-web` (Prettier). |
| `make test` | `test-api` (unit and API tests, no database) and `test-web` (Vitest, coverage threshold 80%). |
| `make test-integration` | Tests against a real PostgreSQL (`TEST_DATABASE_URL` required) and Redis (`TEST_REDIS_URL`; skipped without it unless `FUTVERSO_REQUIRE_REDIS=1`). |
| `make test-all` | Every API test (unit, API, integration) with coverage; fails under 85%. Web tests are not included. |
| `make migrate` | `alembic upgrade head`. |
| `make migrate-check` | `alembic check`: fail if the models and the migrated schema drift. |
| `make openapi` | Regenerate `apps/api/openapi.json`. |
| `make openapi-check` | Fail if `apps/api/openapi.json` is out of date. |
| `make audit` | `audit-api` (`uv audit`, OSV, runtime and dev) and `audit-web` (`pnpm audit`: runtime at any severity, dev tooling at high and above). Needs network. |
| `make client` / `make client-check` | Regenerate / verify the TypeScript client from `apps/api/openapi.json`. |
| `make dev-web` / `make build-web` / `make start-web` | Run the web app with hot reload / build it / serve the build (`WEB_PORT`, `API_INTERNAL_URL`). |
| `make e2e-web` | Build, then run Playwright (desktop and mobile, axe) against a stub API. |
| `make secrets-scan` | Scan the full git history for secrets with gitleaks (`GITLEAKS=/path/to/gitleaks` if not on `PATH`). |
| `make dev-api` | Run the API on the host with auto-reload. |
| `make dev-worker` | Run a Celery worker on the host (`REDIS_URL` from `.env`, e.g. the Compose Redis). |
| `make dev` | Build and start the Compose stack and wait until it is healthy. |
| `make dev-workers` | `make dev` plus the Celery worker and beat (profile `workers`). |
| `make worker-smoke` | Send `futverso.system.ping` to the Compose worker and wait for the result. |
| `make down` | Stop the Compose stack (worker and beat included), keeping the data volumes. |
| `make build` | Build the API and web images (`futverso-api:local`, `futverso-web:local`). |
| `make logs` | Follow Compose logs (`SERVICE=api`, `web`, `worker`, `beat`, ... to filter). |
| `make ps` | Show the Compose services. |
| `make dev-migrate` | Build the API image and re-run the one-shot migration container against the Compose database. `make migrate` runs Alembic on the host. |
| `make clean-volumes CONFIRM=yes` | Destructive: delete the Compose data volumes. |
| `make compose-smoke` | Full-stack smoke test, the same script CI runs, in a throwaway Compose project (`futverso-smoke`): build, start everything including the workers, probe it, then delete that project's containers and volumes. Uses the same ports as `make dev`, so stop that first. |
| `make ingest-sync INGEST_ARGS="FILE --source SLUG --season-ref REF --actor HANDLE"` / `make ingest-report INGEST_ARGS="--source SLUG --season-ref REF"` | Stage and reconcile a fictional feed file, then print the scope's run, counts, issues and unmapped keys (see [Ingesting a fictional feed](#ingesting-a-fictional-feed)). |
| `make ingest-backfill INGEST_ARGS="--source SLUG --http --competition-ref REF --actor HANDLE"` | Start the `fictional-feed` service and run `ingest backfill` in the Compose `api` container (see [HTTP harness and backfill](#http-harness-and-backfill)). |
| `make ingest-job INGEST_ARGS="--source SLUG --season-ref REF --file FEED"` | Run one scheduled ingestion sync on the Compose worker (`python -m futverso.cli.ingest_job`) and print its outcome; exit 1 when the job is dead. |
| `make seed-demo` | Load the fictional demo dataset (28 invented clubs, a 20-club and a 24-club edition, a two-legged playoff; 12 dataset releases) into `DATABASE_URL` through the admin CLI. Runs only with `APP_ENV=local` or `test`; idempotent; `SEED_ARGS=--dry-run` keeps nothing. For the Compose stack: `docker compose exec api python -m futverso.cli.admin seed-demo`. |

Each aggregate also has `-api` and `-web` variants. The aggregates (`setup`, `lint`,
`format`, `test`, `audit`) run both halves, so they need Python/uv **and** Node 26/pnpm;
use the `-api` targets for an API-only environment.

## Admin CLI

`python -m futverso.cli.admin` (run from `apps/api` with `uv run`, or inside the `api`
container) writes through the domain services; there is no write API
([ADR-021](docs/adr/ADR-021-admin-cli-and-demo-seed.md)).

| Command | What it does |
|---|---|
| `import-rules FILE --actor HANDLE` | Validate a ruleset file (envelope + config v1) and store it; the same file again is a no-op. |
| `validate-rules [FILE] [--season COMPETITION/LABEL]` | Validate a file offline and/or run the structure check of a stored season (read-only). |
| `map-club --source SLUG --external-id ID --club SLUG --actor HANDLE [--confirm]` | Propose (and confirm) a source's club id mapping; the same target again returns it (and `--confirm` confirms it). |
| `map-season`, `map-stage`, `map-round`, `map-venue`, `map-match` | The same for a season (`--season COMPETITION/LABEL`), stage (`--stage SLUG`), round (`--round SEQUENCE`), venue (`--venue SLUG`) or an existing match (`--match-id ID`); `--external-id` is the key `ingest report` lists. |
| `review-mapping ID --decision confirm\|reject --actor HANDLE` | Review a proposed mapping. |
| `ingest sync FILE --source SLUG --season-ref REF --actor HANDLE [--resume-run-id ID] [--max-pages N]` | Stage a feed file of a synthetic source, then reconcile the scope ([ADR-022](docs/adr/ADR-022-ingestion-contract-runs-and-staging.md), [ADR-023](docs/adr/ADR-023-reconciliation-and-quarantine.md)). |
| `ingest backfill --source SLUG (--http \| --file FEED) (--competition-ref REF \| --season-ref REF...) --actor HANDLE [--limit N] [--max-pages N] [--resume]` | Sync and reconcile several seasons, one after another, stopping at the first failure; never publishes ([ADR-028](docs/adr/ADR-028-http-provider-harness-and-backfill.md)). |
| `ingest backfill --source openfootball-football-json --http --pin SHA40 (--competition-ref br.1 \| --season-ref 2025/br.1) --actor HANDLE [--resume]` | Fetch an approved real source at a pinned commit: one request per file, at most once a day per season (`FETCH_TOO_SOON`), no `--file` or `--dry-run` ([ADR-031](docs/adr/ADR-031-openfootball-adapter.md)). |
| `ingest reconcile --source SLUG --season-ref REF --actor HANDLE` | Reconcile the scope again (after mapping keys). |
| `ingest report --source SLUG --season-ref REF [--limit N] [--code CODE]` | Latest run (with `created_by`), counts, open issues, unmapped keys, the coverage of the mapped seasons and the last five scheduled `jobs` (read-only). |
| `ingest approve --source SLUG --season-ref REF --actor HANDLE [--expect-plan CHECKSUM] [--run-id ID] [--limit N]` | Publish the reconciled `new` and `changed` records as one `ingestion` release, or nothing if the plan is stale ([ADR-024](docs/adr/ADR-024-publication-of-ingested-records.md)). |
| `ingest resolve-issue ID --resolution resolved\|ignored --note TEXT --actor HANDLE` | Record a decision on one issue. |
| `coverage show --season COMPETITION/LABEL` | Print a season's coverage report: expected and observed fixtures and scores, reasons, status, readiness and certification (read-only, [ADR-026](docs/adr/ADR-026-coverage-quality-and-edition-certification.md)). |
| `coverage certify --season COMPETITION/LABEL --expect-report CHECKSUM --note TEXT --actor HANDLE` | Certify a ready season as of the report whose `report_checksum` was read; it lapses with the next release of the season. |
| `coverage revoke --season COMPETITION/LABEL --note TEXT --actor HANDLE` | Withdraw a season's latest certification. |
| `source register --slug SLUG --name TEXT --kind KIND --actor HANDLE [--homepage-url URL] [--terms-url URL] [--attribution TEXT] [--raw-retention-days N]` | Register a non-synthetic source, `pending` with every use off ([ADR-030](docs/adr/ADR-030-takedown-staged-purge-and-source-cli.md)). |
| `source review --source SLUG --status approved\|rejected\|pending [--uses all\|storage,display,...] --note TEXT --reviewed-on YYYY-MM-DD --actor HANDLE` | Record a licence review (the actor is the reviewer). |
| `source purge --source SLUG --before ISO-DATETIME [--raw] [--staged] --actor HANDLE` | Drop raw and/or staged payloads stored before a time; checksums stay. |
| `source takedown\|reinstate --source SLUG [--season COMPETITION/LABEL] --reason TEXT [--effective-at ISO-DATETIME] --actor HANDLE` | Withhold (or restore) a source's results in public reads; no revision is deleted. |
| `source show --source SLUG` | Print a source's review and the withholds in effect (read-only). |
| `add-adjustment ... --actor HANDLE` | Publish a point adjustment, `--amends ID` or `--revokes ID`, as one dataset release. |
| `seed-demo [--actor HANDLE]` | Load the fictional demo dataset (local/test only). |

Every write command takes `--dry-run` (everything runs, then rolls back after the deferred
checks). Output: one JSON object on stdout and one JSON audit line on stderr. Exit codes:
0 ok, 1 rejected, 2 bad usage, 3 environment (database unreachable, invalid settings, seed
refused, or an unexpected error: `INTERNAL_ERROR`, never a traceback). Rule files are
fictional examples in [`apps/api/src/futverso/seed/rulesets`](apps/api/src/futverso/seed/rulesets).

`python -m futverso.cli.ingest_job --source SLUG --season-ref REF --file FEED [--actor
HANDLE] [--timeout S]` is a separate broker client, not an admin command: it sends one
scheduled ingestion sync to a running worker (`make ingest-job` in Compose), waits, and
prints the job's outcome as one JSON object. Exit codes: 0 succeeded or skipped (a run of
the scope was in progress), 1 dead, timed out or failed, 2 bad usage.

### Ingesting a fictional feed

`ingest sync` reads `.csv` files only from `INGEST_FILES_DIR` (an absolute, existing
directory), by default the packaged fictional feeds in
[`apps/api/src/futverso/seed/ingestion`](apps/api/src/futverso/seed/ingestion); a path
outside it is refused with `FILE_NOT_ALLOWED` and never printed. Only synthetic sources
can be ingested until the Stage 03 licence gate. With the demo dataset loaded:

```bash
cd apps/api
uv run python -m futverso.cli.admin ingest sync futverso-demo-feed-2032.csv \
  --source futverso-demo --season-ref 2032 --actor cli:you
uv run python -m futverso.cli.admin ingest report --source futverso-demo --season-ref 2032
uv run python -m futverso.cli.admin map-season --source futverso-demo \
  --external-id liga-ficticia-demo/2032 --season liga-ficticia-demo/2032 --confirm --actor cli:you
uv run python -m futverso.cli.admin ingest reconcile --source futverso-demo \
  --season-ref 2032 --actor cli:you
```

The six records stay quarantined until their season, stage and round keys are mapped
(`ingest report` lists those keys and the records each one blocks). Once they are, a
record that describes a seeded match that has no mapping is reported as
`MATCH_NOT_MAPPED`: nothing is attached by name, and `map-match` links the two explicitly.

The seed's 2033 season has its structure but no matches; the packaged 2033 feed fills it.
Map its season, stage and round (the clubs are already mapped), preview the approval and
publish exactly that plan ([ADR-024](docs/adr/ADR-024-publication-of-ingested-records.md)):

```bash
cd apps/api
admin() { uv run python -m futverso.cli.admin "$@"; }
admin ingest sync futverso-demo-feed-2033.csv --source futverso-demo --season-ref 2033 --actor cli:you
admin map-season --source futverso-demo --external-id liga-ficticia-demo/2033 \
  --season liga-ficticia-demo/2033 --confirm --actor cli:you
admin map-stage --source futverso-demo --external-id liga-ficticia-demo/2033/pontos-corridos \
  --season liga-ficticia-demo/2033 --stage pontos-corridos --confirm --actor cli:you
admin map-round --source futverso-demo --external-id liga-ficticia-demo/2033/pontos-corridos/r01 \
  --season liga-ficticia-demo/2033 --stage pontos-corridos --round 1 --confirm --actor cli:you
admin ingest reconcile --source futverso-demo --season-ref 2033 --actor cli:you
admin ingest approve --source futverso-demo --season-ref 2033 --actor cli:you --dry-run
admin ingest approve --source futverso-demo --season-ref 2033 --actor cli:you \
  --expect-plan CHECKSUM_FROM_THE_DRY_RUN
```

The ten published matches carry `source_refs` naming `futverso-demo` and their feed ids
([ADR-025](docs/adr/ADR-025-source-references-on-the-match-resource.md)).

### HTTP harness and backfill

Task 03.7a adds the generic HTTP harness the first real source will use
([ADR-028](docs/adr/ADR-028-http-provider-harness-and-backfill.md)): timeouts and a total
deadline, bounded retries with full jitter and `Retry-After`, request spacing, a request
budget, a response size cap, a host allow-list, no redirects, no proxy variables, and an
API key sent in a header only and never logged. Until the licence gate it only reaches
`.example` hosts, through these settings (see [.env.example](.env.example)):

| Variable | Default | Meaning |
|---|---|---|
| `INGEST_HTTP_BASE_URL` | unset | Feed base URL: https, or http in `local`/`test`; a listed host; no credentials, query or fragment |
| `INGEST_HTTP_ALLOWED_HOSTS` | empty | Comma-separated hosts, each `example` or `*.example`; at most 10 |
| `INGEST_HTTP_API_KEY` / `INGEST_HTTP_API_KEY_HEADER` | unset / `X-Api-Key` | The key and the header it is sent in |
| `INGEST_HTTP_TIMEOUT_SECONDS` | 10 | Per-operation timeout; each attempt has a 3× total deadline |
| `INGEST_HTTP_MAX_ATTEMPTS` / `INGEST_HTTP_MAX_RETRY_WAIT_SECONDS` | 3 / 30 | Attempts per request; longest jitter or `Retry-After` waited in process |
| `INGEST_HTTP_MIN_INTERVAL_SECONDS` / `INGEST_HTTP_MAX_REQUESTS` | 1.0 / 500 | Spacing between requests and the request budget of one provider instance |
| `INGEST_HTTP_MAX_RESPONSE_BYTES` | 5242880 | Largest response body (decoded) |

The fictional feed it is tested against serves the packaged CSVs as JSON
(`uvicorn --factory futverso.seed.fictional_feed:create_app`, `local` and `test` only;
`FICTIONAL_FEED_API_KEY` makes it require the key).

Task 03.7b adds `ingest backfill`: it checks the source (synthetic and approved) before any
request, discovers the seasons of `--competition-ref` (or takes `--season-ref`), then syncs
and reconciles each one in turn. With `--resume`, a season whose latest run succeeded is
`skipped` (a scheduled run counts too) and a failed one continues from its committed cursor
(the same run); `--limit` caps the seasons synced and `--max-pages` the pages per season,
so `--max-pages 1 --resume` advances one page per call. It stops at the first failure (exit
1, with the seasons done so far) and never publishes. A `--dry-run` keeps nothing but still
sends its requests. In Compose, after `make seed-demo`:

```bash
make ingest-backfill INGEST_ARGS="--source futverso-demo --http \
  --competition-ref liga-ficticia-demo --actor cli:you --dry-run"
```

`--file FEED` backfills from a packaged CSV feed instead (the same feed allow-list as
`ingest sync`).

The first fetch of the real openfootball source (`2025/br.1`, staged and reconciled, never
published) is a manual procedure: [docs/runbooks/openfootball.md](docs/runbooks/openfootball.md)
(the pin, the exact source row, the verification queries, the takedown drill and the error
codes; any error stops the run, with no retry within 24 h).

## Continuous integration

The `CI` workflow ([.github/workflows/api-ci.yml](.github/workflows/api-ci.yml),
[ADR-014](docs/adr/ADR-014-ci-pipeline-github-actions.md)) runs on every pull request to
`staging` or `production`, on every push to those branches and on manual dispatch. There
are no path filters. Superseded runs of the same pull request are cancelled; push runs are
not. The workflow only has `contents: read` and uses no secrets.

| Job | Steps (reproduce locally with) |
|---|---|
| `quality` | `make lock-check`, `make setup-api`, `make lint-api`, `make openapi-check`, `make audit-api` |
| `unit` | `make setup-api`, `make test-api` |
| `integration` | PostgreSQL 17 (UTF-8) and Redis 8 services; `make setup-api`; version/encoding probes; `make migrate`, `make migrate-check`, `make test-integration`, `make test-all` with `FUTVERSO_REQUIRE_DB=1` and `FUTVERSO_REQUIRE_REDIS=1` |
| `secrets` | Checksum-verified gitleaks binary; `make secrets-scan` over the full history |
| `container` | hadolint on `apps/api/Dockerfile`, `docker compose config`, `docker build` of the API image, non-root/import/migrations/commit checks |
| `web-container` | hadolint on `apps/web/Dockerfile`, `docker build` of the web image from the repository root, non-root check, smoke test (healthcheck, `/` in pt-BR, `/api` proxy answers 502 with no API) |
| `compose-smoke` | `make compose-smoke`: the whole Compose stack with the workers profile; homepage, readiness and version through the web proxy, migrations at head, worker ping, beat heartbeat, a short Redis outage, data kept across `down`/`up`, the demo seed (12 releases, `GET /api/v1/matches` through the proxy, an idempotent second run), coverage and certification (`coverage certify` of 2031, `GET /api/v1/seasons/{id}/coverage` and `GET /api/v1/sources` through the proxy), the scheduled ingestion job (no beat entry by default, a job on the worker through `ingest_job`, `jobs` in `ingest report`, nothing published, a dead letter for an unknown source), `ingest backfill --http` against the `fictional-feed` service (dry run, a backfill that stages nothing new, `--resume` skipping both seasons, a wrong key refused, `HTTP_NOT_CONFIGURED` without the per-command feed settings, nothing published), the `api` settings with `APP_ENV=staging` and blank `INGEST_HTTP_*` defaults (with and without `.env`), the source attribution in the coverage API, the real openfootball source refused before any request while unregistered or pending (its host never in the output or logs), no password or feed key in the logs; logs dumped on failure, project always removed |
| `web` | `make setup-web`, `make client-check`, `make lint-web`, `make test-web`, `make build-web`, `make audit-web` |
| `web-e2e` | `make setup-web`, Playwright Chromium install, `make e2e-web` (report uploaded on failure) |
| `ci-ok` | Fails unless all nine jobs succeeded. This is the single check to require in branch protection. |

To reproduce the integration job, point `TEST_DATABASE_URL` and `DATABASE_URL` at an empty
UTF-8 database on `127.0.0.1` whose role has `CREATEDB`, then run the targets above.
`make audit-api` queries `api.osv.dev`; if OSV is unreachable or down, the target (and the CI
`quality` job) fails rather than passing silently, so re-run it once the service is back.

Dependabot ([.github/dependabot.yml](.github/dependabot.yml)) proposes weekly updates
(Monday 06:00 America/Sao_Paulo, 7-day cooldown) for uv in `apps/api` (minor and patch
grouped, `build:` commits), the Dockerfile base images (Python stays on 3.13.x, Node on
its LTS major) and the
Compose service images (no major PostgreSQL/Redis upgrades; `build:` commits), the npm
workspace (minor and patch grouped; no TypeScript, ESLint or `@types/node` majors;
`build:` commits) and GitHub Actions (grouped, `ci:` commits), targeting `staging`, the
default branch. Dependabot pull requests are never
auto-merged.

## Tests

```bash
make test-api                               # API only; no PostgreSQL required
make test-web                               # web only; needs Node 26 and pnpm
export TEST_DATABASE_URL=postgresql+psycopg://futverso:change-me@localhost:5432/futverso_test
export TEST_REDIS_URL=redis://127.0.0.1:6379/15  # optional: Celery round-trip tests
make test-integration                       # fails if TEST_DATABASE_URL is missing
make test-all                               # coverage report, --cov-fail-under=85
```

Integration tests create and drop uniquely named scratch databases on the same server for
the migration round trip, so the role in `TEST_DATABASE_URL` needs `CREATEDB`. Tests never
use SQLite and block outbound network access (only loopback hosts are allowed). The Redis
tests start an in-process worker on a unique queue and delete only the keys they create;
use a dedicated database index such as `/15`.

## OpenAPI contract

`apps/api/openapi.json` is a committed artifact generated by
`python -m futverso.cli.openapi export` (`make openapi`). Regenerate and commit it whenever
the API changes; `make openapi-check` verifies it is in sync. See
[ADR-013](docs/adr/ADR-013-openapi-contract-artifact.md).

## Repository layout

```text
apps/api/                     FastAPI service (src/futverso), Alembic migrations, tests, Dockerfile
apps/web/                     Next.js web app (App Router), unit and Playwright tests, Dockerfile
packages/api-client/          TypeScript client generated from apps/api/openapi.json
infra/postgres/initdb/        PostgreSQL init scripts for the Compose stack
compose.yaml                  Docker Compose local stack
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
- [Web app README](apps/web/README.md)
- [API client README](packages/api-client/README.md)
