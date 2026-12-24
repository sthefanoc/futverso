# Futverso API

FastAPI service for Futverso. Python 3.13, src layout (`src/futverso`), dependencies
managed by uv with a committed `uv.lock`. Run commands from the repository root through the
[Makefile](../../Makefile), or from this directory with `uv run`.

## Layout

```text
src/futverso/
  main.py              create_app() factory and lifespan (engine + sessionmaker)
  core/config.py       Settings (pydantic-settings, process environment only)
  core/db.py           Base (naming convention), engine, sessionmaker, get_session/SessionDep
  core/errors.py       Problem Details model, AppError, NotFoundError, exception handlers
  core/pagination.py   Keyset cursor codec and list limits (ADR-016)
  core/logging.py      JSON log formatter and configure_logging()
  core/request_id.py   X-Request-ID context and pure ASGI request middleware
  api/health.py        /health/live and /health/ready
  api/deps.py          Shared dependencies (SettingsDep, SessionDep)
  api/v1/router.py     api_v1_router (prefix /api/v1)
  api/v1/version.py    /api/v1/version
  cli/openapi.py       Deterministic OpenAPI export
  cli/worker_smoke.py  Send futverso.system.ping to a worker and wait (smoke check)
  workers/celery_app.py  create_celery_app() factory; lazy `app` for `celery -A`
  workers/tasks.py     System tasks (ping, heartbeat)
  workers/scheduler.py Beat schedule
  workers/signals.py   Worker JSON logging and per-task log context
  modules/catalog/     Catalog domain module (competitions, rulesets, seasons, clubs, aliases,
                       stages, participations, rounds, venues)
migrations/            Async Alembic environment and revisions
tests/unit/            Pure unit tests
tests/api/             HTTP tests through httpx.ASGITransport (no database)
tests/integration/     Real PostgreSQL and Redis tests (marker: integration)
openapi.json           Committed OpenAPI contract
```

## Settings

Settings are read from the process environment only (no implicit `.env` loading). The root
Makefile passes `../../.env` to `uv run --env-file` when that file exists.

| Variable | Default | Secret | Notes |
|---|---|---|---|
| `APP_ENV` | `local` | no | `local`, `test`, `staging` or `production`. |
| `DATABASE_URL` | required | yes | `postgres://` and `postgresql://` are normalized to `postgresql+psycopg://`; other schemes are rejected. |
| `MIGRATION_DATABASE_URL` | unset | yes | Used by Alembic; falls back to `DATABASE_URL`. |
| `REDIS_URL` | `redis://localhost:6379/0` | yes | Celery broker and result backend (worker, beat, smoke CLI). The API does not use it. |
| `WORKER_HEARTBEAT_SECONDS` | `300` | no | Beat heartbeat interval, 5 to 86400. |
| `LOG_LEVEL` | `INFO` | no | `CRITICAL`, `ERROR`, `WARNING`, `INFO` or `DEBUG` (case-insensitive). |
| `ALLOWED_ORIGINS` | empty | no | Comma-separated explicit origins. `*` is rejected. Empty disables CORS. |
| `WEB_BASE_URL` | `http://localhost:3000` | no | Public web URL (used by later tasks). |
| `API_DOCS_ENABLED` | derived | no | Defaults to `true` for `local`/`test`, `false` for `staging`/`production`. |
| `READINESS_TIMEOUT_SECONDS` | `2.0` | no | Greater than 0, at most 10. Also sets libpq `connect_timeout` (rounded up, minimum 2 s as enforced by libpq). |
| `GIT_COMMIT_SHA` | unset | no | Reported by `/api/v1/version` if it matches `^[0-9a-f]{7,40}$`, else `unknown`. |
| `TEST_DATABASE_URL` | unset | yes | Integration tests only. |
| `FUTVERSO_REQUIRE_DB` | unset | no | `1` makes integration tests fail instead of skip without `TEST_DATABASE_URL`. |
| `TEST_REDIS_URL` | unset | yes | Redis integration tests only; use a dedicated database index (e.g. `/15`). |
| `FUTVERSO_REQUIRE_REDIS` | unset | no | `1` makes the Redis tests fail instead of skip without `TEST_REDIS_URL`. |

Secret values are `SecretStr`: they are redacted in `repr()` and never included in
validation errors (`hide_input_in_errors=True`).

## Endpoints

| Method and path | Response |
|---|---|
| `GET`/`HEAD /health/live` | `200 {"status":"ok"}`. Never touches the database. |
| `GET`/`HEAD /health/ready` | `200 {"status":"ready"}` if `SELECT 1` succeeds within `READINESS_TIMEOUT_SECONDS`, otherwise `503 {"status":"not_ready"}`. `Cache-Control: no-store`. |
| `GET /api/v1/version` | `{"service":"futverso-api","version":"0.1.0","commit":"<sha or unknown>"}` |
| `GET /api/v1/competitions` | Catalog list (see below). Filters `country_code`, `category`. |
| `GET /api/v1/competitions/{slug}` | One competition; unknown slug is 404. |
| `GET /api/v1/competitions/{slug}/seasons` | Seasons of a competition, newest label first. Filter `status`. Unknown competition is 404. |
| `GET /api/v1/seasons/{season_id}` | Season with its competition and full ruleset (config, checksum, regulation URI). |
| `GET /api/v1/clubs` | Catalog list. Filters `country_code`, `state_code`, `active`. |
| `GET /api/v1/clubs/{club_id}` | Club with its aliases (ordered by `valid_from`, open start first). |
| `GET /api/v1/seasons/{season_id}/stages` | Stages of a season in order of play, with the effective ruleset (`ruleset_source` `stage` or `season`) and the group codes. Filter `type`. Unknown season is 404. |
| `GET /api/v1/stages/{stage_id}/rounds` | Rounds of a stage by `sequence`; `number` is the official round number or null. Unknown stage is 404. |
| `GET /api/v1/matches` | Matches in kickoff order with their current revision (date-only kickoffs after the timed ones of the day, unknown dates last). Filters `season_id`, `stage_id`, `round_id`, `club_id`, `status`, `from`, `to` (inclusive local dates). Unknown filter ids give `[]`. `meta.dataset_version` is the latest release, read in the same snapshot. Each match has `source_refs` from its published revisions, display-approved sources only ([ADR-025](../../docs/adr/ADR-025-source-references-on-the-match-resource.md)). |
| `GET /api/v1/matches/{match_id}` | One match with its current revision; unknown match is 404. |
| `GET /openapi.json` | Always served. |
| `GET /docs`, `GET /redoc` | Only when docs are enabled. |

## Errors

Every error is an [RFC 9457](https://www.rfc-editor.org/rfc/rfc9457) problem document with
media type `application/problem+json`:

```json
{
  "type": "about:blank",
  "title": "Not Found",
  "status": 404,
  "detail": "Resource not found.",
  "instance": "/api/v1/nope",
  "code": "NOT_FOUND",
  "request_id": "5207334ec9934b26857fbd62bacae2bc"
}
```

| Case | Status | `code` |
|---|---|---|
| Unknown route | 404 | `NOT_FOUND` |
| Wrong method (keeps the `Allow` header) | 405 | `METHOD_NOT_ALLOWED` |
| Other `HTTPException` | its status | `HTTP_ERROR` |
| Request validation | 422 | `VALIDATION_ERROR`, plus `errors: [{loc, msg, type}]` (inputs are never echoed) |
| `AppError` subclass | `status` class attribute | `code` class attribute |
| Unhandled exception | 500 | `INTERNAL_ERROR`, fixed generic `detail`; the traceback is logged once, server-side only. Rendered by `UnhandledExceptionMiddleware` inside the middleware stack, so CORS and `X-Request-ID` headers are present |

`instance` is the request path without query string. `request_id` always equals the
`X-Request-ID` response header. Define domain errors by subclassing
`futverso.core.errors.AppError` and setting `status`, `code` and optionally `title`/`type`.

## Request IDs and logging

- An inbound `X-Request-ID` is kept if it matches `^[A-Za-z0-9._-]{1,128}$`; otherwise a new
  `uuid4().hex` is generated. The value is echoed on every response, including errors.
- Logs are one JSON object per line on stdout with `timestamp` (UTC ISO 8601), `level`,
  `logger`, `message`, `request_id` and a fixed whitelist of extra fields (`method`, `path`,
  `status_code`, `duration_ms`, `error_type`, `task_state`). Unknown `extra=` keys are
  dropped. Lines emitted inside a Celery task also carry `task_id` and `task_name`.
- Each request emits one `futverso.access` line. Uvicorn's own access log is disabled
  (`--no-access-log`, and the `uvicorn.access` logger is silenced) because it includes
  query strings and client addresses.

## Workers

Celery 5.7 with Redis as broker and result backend
([ADR-005](../../docs/adr/ADR-005-redis-celery-jobs-single-beat.md)). The API never imports
`futverso.workers`; the worker and beat are separate processes:

```bash
uv run celery -A futverso.workers.celery_app worker --loglevel=INFO --concurrency=1
uv run celery -A futverso.workers.celery_app beat --schedule=/tmp/celerybeat-schedule
uv run python -m futverso.cli.worker_smoke --timeout 30   # exit 0 ok, 1 failure, 2 usage
```

(`make dev-worker` runs the first one with the root `.env`.) Delivery is at-least-once
(`acks_late`, `reject_on_worker_lost`, prefetch 1), JSON only, 300 s hard / 240 s soft time
limits. `/health/ready` does not check Redis, because the API does not need it.

Adding a task:

- Name it `futverso.<module>.<action>` and use `@shared_task(name=...)`.
- Make it **idempotent**: it may run more than once for the same message.
- Take and return JSON values only; validate arguments; never log arguments or results.
- Keep it under the time limits (or set its own, below the 3600 s visibility timeout).
- If it needs the database, open a synchronous SQLAlchemy session inside the task (no
  `asyncio.run`), and add `migrate` to the worker's `depends_on` in `compose.yaml`.
- Test it eagerly with `task.apply(...)` in `tests/unit/`, and through Redis in
  `tests/integration/test_worker_redis.py` if delivery matters.

## Database sessions

`SessionDep` yields one `AsyncSession` per request. The dependency never commits: services
own the transaction. If the endpoint raises, the session is rolled back; it is always
closed, returning its connection to the pool. The engine is created in the lifespan
(`pool_pre_ping=True`, `hide_parameters=True` so bound values never appear in error
messages or logged tracebacks) and disposed on shutdown. The schema is never created at startup.

## Migrations

```bash
make migrate                                           # alembic upgrade head
make migrate-check                                     # alembic check (CI runs it after migrate)
cd apps/api
uv run alembic revision --autogenerate -m "add clubs"  # needs a migrated database
# Review the generated file in migrations/versions/ before committing it.
uv run alembic upgrade head
uv run alembic downgrade -1
uv run alembic check                                   # fails if models and schema drift
```

`migrations/env.py` is async (`async_engine_from_config` + `connection.run_sync`) and reads
`MIGRATION_DATABASE_URL`, falling back to `DATABASE_URL`. File names follow
`YYYYMMDD_<rev>_<slug>.py`. Revisions:

| Revision | Name | Content |
|---|---|---|
| `068eed79570d` | `baseline` | Empty baseline. |
| `3f9246a44bb2` | `catalog core` | Catalog tables and the ruleset immutability trigger. |
| `4270b90f978f` | `competition structure` | `venue`, `participation`, `stage`, `stage_membership`, `round`; `UNIQUE (id, competition_id)` on `season` (ADR-017). |

Every domain module's `models` is imported in `migrations/env.py`, so autogenerate and
`alembic check` see its tables. Domain errors never carry PostgreSQL messages: services
raise them `from None` with fixed texts.

## Catalog module

`futverso.modules.catalog` is the first domain module (ADR-006, ADR-007,
[docs/data-model.md](../../docs/data-model.md)). Its layers:

- `models.py`: ORM models. Relationships are view-only and `lazy="raise"`, so related rows
  are loaded explicitly and never by an implicit async lazy load.
- `rules.py`: `RulesetConfigV1`, the canonical JSON and the SHA-256 checksum.
- `normalization.py`: `normalize_name()` for alias lookup.
- `structure.py`: the pure consistency check of a season's stages against their
  effective rulesets (advancement targets, group and knockout rules; ADR-017).
- `repository.py`: queries. Repositories never commit.
- `service.py`: write functions (`create_competition`, `register_ruleset`, `create_season`,
  `create_club`, `add_club_alias`, and since 02.2a `create_venue`, `create_participation`,
  `set_participation_status`, `create_stage`, `add_stage_member`, `create_round`) and the
  read-only `check_season_structure`. Each commits its own transaction and maps constraint
  violations to domain errors (`errors.py`). They are entry points for the future admin
  CLI and ingestion; nothing is writable over HTTP.
- `queries.py`: read services used by the API (keyset pagination, 404 for unknown ids).
- `schemas.py`: response DTOs and strict query models; `router.py`: the read endpoints.

Lists follow [ADR-016](../../docs/adr/ADR-016-list-pagination-contract.md):
`{items, next_cursor, meta: {limit}}`, `limit` 1 to 100 (default 25), a fixed sort ending
with `id`, and an opaque cursor bound to the endpoint and its filters. Errors: 400
`INVALID_CURSOR`, 404 `NOT_FOUND`, 422 `VALIDATION_ERROR` (also for unknown query
parameters). Timestamps and `normalized_name` are never exposed.

Rulesets are immutable: the database trigger rejects every `UPDATE` and `DELETE`, and a
correction is a new version. Registering the same version with the same configuration is
idempotent. All test data is fictional (country `ZZ`, `.example` URIs).

Competition structure (ADR-017): a stage inherits its season's ruleset unless it names an
override of the same competition; groups are a `group_code` on the stage membership;
participations are never deleted (a club that leaves becomes `withdrawn` or `excluded`);
composite foreign keys keep stages, memberships and participations inside one season and
competition. No club or round count is fixed in code.

## Ingestion module

`futverso.modules.ingestion` (Stage 03, [ADR-022](../../docs/adr/ADR-022-ingestion-contract-runs-and-staging.md))
stages source data, reconciles it ([ADR-023](../../docs/adr/ADR-023-reconciliation-and-quarantine.md))
and publishes it ([ADR-024](../../docs/adr/ADR-024-publication-of-ingested-records.md)).

- `contract.py`: the `FootballProvider` protocol, `Coverage`, `Page`, the provider DTOs
  (`ProviderMatchDTO` mirrors the match revision rules) and the provider errors
  (`SOURCE_UNAVAILABLE`, `INVALID_SCHEMA`, `INVALID_CURSOR`).
- `synthetic_csv.py`: `SyntheticCsvProvider`, a provider over a local CSV file of
  fictional matches (see `HEADER`); no network.
- `models.py`, `repository.py`: `ingestion_run`, `staging_record`, `ingestion_issue`.
- `service.py`: `sync(session, provider=..., source_id=..., season_ref=..., actor=...)`
  fetches page by page, records the raw rows through `provenance.service`, stages the
  normalised rows (an identical reimport writes nothing), writes issues for invalid rows
  and commits the cursor with each page. A failed run resumes with `resume_run_id`; a
  second run of the same source and season fails with `RUN_IN_PROGRESS`. Only approved
  synthetic sources with storage are accepted until the Stage 03 licence gate.
- `publish.py`: `approve(session, source_id=..., season_ref=..., actor=...)` publishes the
  scope's reconciled records as one `ingestion` release through
  `matches.service.publish_release`, confirms the created matches' mappings and marks the
  records `published`. Verdicts are derived again first: a stale batch is refused whole
  (`PLAN_STALE`). `make ingest-approve INGEST_ARGS="... --dry-run"` previews the plan and
  its checksum; `--expect-plan CHECKSUM` publishes exactly that plan.

Fixtures for tests live in `tests/fixtures/ingestion/` (fictional clubs and matches).

## OpenAPI export

```bash
make openapi          # writes apps/api/openapi.json
make openapi-check    # exits 1 if the committed file is stale
uv run python -m futverso.cli.openapi export --output /tmp/openapi.json
```

The exporter builds the app from fixed placeholder settings (no environment, database or
lifespan) and writes `json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False)`
plus a trailing newline. `info.version` is the package version; the git commit is never
included, so the file is byte-for-byte reproducible.

Without `--output`, the exporter writes to `apps/api/openapi.json` only when it runs from a
source checkout (a `pyproject.toml` next to the target). In a non-editable install, such as
the container image, it exits with status 2 and asks for `--output`.

## Container image

`apps/api/Dockerfile` builds a multi-stage image ([ADR-015](../../docs/adr/ADR-015-container-images-and-local-stack.md)):

- Base `python:3.13.18-slim-trixie` and `ghcr.io/astral-sh/uv:0.14.0`, both pinned by tag
  and digest. Runtime dependencies come from `uv.lock` (`uv sync --locked --no-dev`); the
  project is installed non-editable into `/app/.venv`. No dev tools, tests or uv in the
  runtime stage.
- Runs as the numeric non-root user `10001:10001`; application files are owned by root and
  read-only for that user.
- `CMD` starts `uvicorn futverso.main:create_app --factory` on port 8000 without the
  access log. The same image runs migrations: `alembic upgrade head` (the one-shot
  `migrate` Compose service).
- `HEALTHCHECK` calls `/health/live` with the Python standard library (no curl).
- The `GIT_COMMIT_SHA` build argument is baked into the environment, so
  `/api/v1/version` reports the commit; `make dev` passes `git rev-parse HEAD`.

```bash
docker build --build-arg GIT_COMMIT_SHA="$(git rev-parse HEAD)" -t futverso-api:local apps/api
```

Building behind a TLS-intercepting proxy: pass the proxy's CA bundle as the optional
BuildKit secret `build_ca` (`--secret id=build_ca,src=/path/to/ca.pem`). It is mounted only
while `uv sync` runs and never stored in a layer.
