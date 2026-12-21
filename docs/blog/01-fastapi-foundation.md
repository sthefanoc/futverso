---
title: "From Django to FastAPI: building a modular football platform"
slug: fastapi-foundation
date: 2026-12-20
tags: [fastapi, sqlalchemy, alembic, python, architecture]
summary: "How Futverso's backend foundation was built: an app factory with a lifespan-owned async engine, a request-scoped SQLAlchemy session that always rolls back and closes, RFC 9457 errors, pure ASGI request IDs, a readiness probe with a hard timeout, async Alembic and a byte-for-byte reproducible OpenAPI contract."
status: draft
---

# From Django to FastAPI: building a modular football platform

## Context

Futverso is a football platform that will grow from a historical standings comparator into
a simulator, prediction models, social games, an AI query layer and a fantasy game. All of
that sits on one backend: a modular monolith in a monorepo, with PostgreSQL as the single
source of truth.

This first article covers task 01.1 of Stage 01: the backend API foundation. No football
yet. The goal is a service that every later feature can rely on: typed configuration,
predictable errors, traceable logs, correct database session handling, explicit migrations
and an API contract that a frontend can generate a client from.

## Problem

A foundation is mostly about things that are invisible when they work:

- A failing request must not leave a transaction open or a connection checked out.
- Every error, including a crash, must have the same shape and carry an ID that matches a
  log line.
- Health probes must answer quickly even when the database hangs.
- Secrets must never appear in logs, error responses or validation messages.
- The OpenAPI document must be reproducible so that CI can diff it and the web app can
  generate a typed client from it.

## Alternatives considered

**Django/DRF vs FastAPI.** Django brings an admin, auth and a mature ORM. The cost is a
synchronous-first ORM, OpenAPI through extra packages, and a framework that tends to own
the architecture. FastAPI gives typed contracts through Pydantic, native async and a
generated OpenAPI document, at the price of building auth and admin tooling ourselves
(planned for Stage 08, through an API/CLI rather than a generic dashboard). The project
chose FastAPI as the only HTTP framework (ADR-001).

**Sync vs async SQLAlchemy.** The API runs on an event loop, so database I/O uses
SQLAlchemy 2's asyncio extension with psycopg 3. Background workers (Celery, task 01.5) are
allowed to use synchronous sessions instead of faking an event loop (ADR-003).

**structlog vs stdlib logging.** structlog is pleasant, but the requirement was small: one
JSON object per line with a request ID. A 40-line `logging.Formatter` subclass does that
without a new dependency, and every library that already logs through the standard library
(uvicorn, SQLAlchemy, Alembic) comes along for free.

## Implementation

### App factory and lifespan

`create_app()` accepts explicit settings, which is what makes the app easy to test and to
export offline:

```python
def create_app(settings: Settings | None = None, *, configure_logs: bool = True) -> FastAPI:
    settings = settings or get_settings()
    if configure_logs:
        configure_logging(settings.log_level_number)

    app = FastAPI(
        title=API_TITLE,
        version=__version__,
        openapi_url="/openapi.json",
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url="/redoc" if settings.docs_enabled else None,
        lifespan=lifespan,
    )
    app.state.settings = settings
```

The engine is created in the lifespan and disposed on shutdown. `create_async_engine` does
not connect, so the app boots even when PostgreSQL is down: liveness stays green and
readiness reports `503`. The schema is never created at startup; that is Alembic's job.

Settings come from the process environment only (`env_file=None`). The Makefile passes a
root `.env` to `uv run --env-file` when one exists. Database URLs are `SecretStr`, and
`postgres://`/`postgresql://` are normalized to `postgresql+psycopg://`. A unit test that
checked "invalid URL errors don't contain the password" failed on the first run: Pydantic
includes the raw input in `ValidationError` messages. The fix was
`hide_input_in_errors=True` in the settings config.

### A session dependency that always cleans up

```python
async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    factory = cast(async_sessionmaker[AsyncSession], request.app.state.sessionmaker)
    session = factory()
    try:
        yield session
    except BaseException:
        await session.rollback()
        raise
    finally:
        await session.close()


# scope="function": teardown runs right after the endpoint returns, before the response is
# sent, so the connection goes back to the pool as early as possible.
SessionDep = Annotated[AsyncSession, Depends(get_session, scope="function")]
```

The dependency never commits; services own the transaction. The interesting question was
whether the installed FastAPI (0.168.3) actually throws endpoint exceptions into the
generator. A test with a fake session asserted the event sequence `["rollback", "close"]`
on a failing endpoint. With the `except` block temporarily removed, it failed with
`[['close']] == [['rollback', 'close']]`, which confirmed that the rollback branch is
reached and tested. The same behaviour was then proven on real PostgreSQL (see Tests).

### Problem Details everywhere

Every error is an RFC 9457 document with two extensions, `code` and `request_id`:

```json
{"type":"about:blank","title":"Not Found","status":404,"detail":"Resource not found.","instance":"/api/v1/nope","code":"NOT_FOUND","request_id":"5207334ec9934b26857fbd62bacae2bc"}
```

Handlers cover Starlette `HTTPException` (404, 405 with the `Allow` header preserved),
`RequestValidationError` (422 with `errors: [{loc, msg, type}]`, never the submitted
value), a new `AppError` base class for domain errors, and `Exception` (500 with a fixed
message; the traceback goes to the log only).

One subtlety: Starlette runs the `Exception` handler inside `ServerErrorMiddleware`, which
sits *outside* user middleware, and re-raises after sending the response. The first version
relied on that handler (reading the request ID from `scope["state"]`), and an independent
review of the pull request found the consequences: 500 responses carried no CORS headers,
and the server logged the exception a second time with `request_id: null`. The fix is a
small pure ASGI `UnhandledExceptionMiddleware`, registered as the innermost user middleware,
that renders the 500 problem response itself, logs once and does not re-raise (unless the
response had already started). CORS and request-ID middleware now wrap every 500. Without
it, the new test failed because the exception escaped the app.

FastAPI always puts a response `model` under `application/json`. A small post-processing
step moves the `ProblemDetails` schema to `application/problem+json` for the 422/500
responses declared on `api_v1_router`, so the contract matches what the server sends.

### Pure ASGI middleware for request IDs

`BaseHTTPMiddleware` would have been shorter, but it wraps the app in a separate task,
buffers streaming responses and changes how exceptions surface. A pure ASGI middleware sets
a `ContextVar`, wraps `send` to add the header and writes one access log line:

```python
        request_id = sanitize_request_id(inbound)
        scope.setdefault("state", {})[_STATE_KEY] = request_id

        status_code = 500
        started = time.perf_counter()

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                headers = MutableHeaders(scope=message)
                headers[REQUEST_ID_HEADER] = request_id
            await send(message)

        with bind_request_id(request_id):
            try:
                await self.app(scope, receive, send_with_request_id)
            finally:
                ...  # one "request completed" line with method, path, status_code, duration_ms
```

Inbound IDs are accepted only if they match `^[A-Za-z0-9._-]{1,128}$`; anything else is
replaced with `uuid4().hex`. The JSON formatter reads the `ContextVar`, so every log line
emitted during a request carries the ID. A real line from the dev server:

```json
{"timestamp": "2026-12-20T23:56:56.357203+00:00", "level": "INFO", "logger": "futverso.access", "message": "request completed", "request_id": "abc-123", "method": "GET", "path": "/api/v1/version", "status_code": 200, "duration_ms": 13.9}
```

The manual smoke test also caught something the unit tests missed: uvicorn's access logger
was still printing lines (with query strings and client addresses) despite
`--no-access-log`, because the logging setup re-enabled propagation for `uvicorn.access`.
That logger is now explicitly silenced.

### A readiness probe with a hard deadline

```python
    try:
        async with asyncio.timeout(settings.READINESS_TIMEOUT_SECONDS):
            await check_database(engine)
    except Exception as exc:  # any failure means "not ready"
        logger.warning(
            "readiness check failed",
            extra={"error_type": type(exc).__name__},
        )
        return JSONResponse(
            NotReadyResponse(status="not_ready").model_dump(), status_code=503, headers=_NO_STORE
        )
```

The engine also passes libpq `connect_timeout` (the readiness timeout rounded up, with the 2-second minimum libpq enforces). Only the
exception class name is logged; `str(exc)` from a driver error can contain host names or
more. A test starts a TCP server that accepts connections and never answers; readiness
returns `503` in under 2 seconds (asserted lower bound 0.4 s) with a 0.5-second timeout, and
no pooled connection is left checked out.

### Async Alembic

`migrations/env.py` uses `async_engine_from_config` with `NullPool` and
`connection.run_sync(do_run_migrations)`. The URL comes from `MIGRATION_DATABASE_URL`,
falling back to `DATABASE_URL`, so a DDL-capable role can be separated from the runtime
role later. Revision files are named `YYYYMMDD_<rev>_<slug>.py`, and the only revision is an
empty `baseline`. `Base.metadata` carries a constraint naming convention so future
autogenerated migrations get stable names.

### Deterministic OpenAPI

`python -m futverso.cli.openapi export` builds the app from a settings subclass whose only
source is explicit init values, so environment variables cannot influence the output. It
writes `json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"` to
`apps/api/openapi.json`; `--check` exits 1 on drift. The git commit is never part of the
document, which keeps it reproducible (ADR-013).

## Tests

All numbers below are from real runs on 2026-12-20 (Python 3.13.18, uv 0.11.32,
PostgreSQL 16.15).

- **Unit (no I/O):** settings defaults, URL normalization and rejection, `*` origin
  rejection, docs toggle per environment, secret redaction in `repr`/`str`/JSON, commit SHA
  validation, request-ID sanitizer, Problem Details builder, JSON formatter.
- **API (httpx `ASGITransport`, database at `127.0.0.1:1`):** liveness 200 while readiness
  503; readiness timeout; hanging-server timeout; version payload; 404/405/422/500 problem
  bodies; request-ID echo and replacement; CORS allowed vs denied preflight; docs toggle;
  session rollback/close with a fake session; deterministic export. `ASGITransport` does
  not run the lifespan, so tests wrap the client in `app.router.lifespan_context(app)`; 500
  tests use `raise_app_exceptions=False`.
- **Integration (real PostgreSQL):** readiness 200; an endpoint that inserts through
  `SessionDep` and then raises leaves 0 rows, while a committing endpoint leaves 1;
  `engine.pool.checkedout() == 0` after each request; spies confirm `rollback` then `close`
  on errors and `close` on success; lifespan disposes the engine; Alembic upgrade → check →
  downgrade → upgrade on a freshly created database; a database error raised with a
  sentinel bound parameter never shows the sentinel in logs.

```text
$ make test
====================== 101 passed, 10 deselected in 1.47s ======================

$ FUTVERSO_REQUIRE_DB=1 make test-integration
====================== 10 passed, 101 deselected in 0.86s ======================

$ make test-all
TOTAL                               490      8     76      7    97%
Required test coverage of 85% reached. Total coverage: 97.35%
============================= 111 passed in 2.54s ==============================
```

`pytest-socket` blocks every non-loopback connection during tests. It worked with psycopg's
async connections and anyio without changes.

## Trade-offs and limitations

- Validation ran on PostgreSQL 16.15 because Docker was not available in the development
  sandbox. PostgreSQL 17 is the target and will be exercised by CI in task 01.2.
- A `SQL_ASCII` cluster breaks the psycopg 3 dialect (text comes back as bytes and the
  server version check fails). The first local cluster was created that way; it now uses
  UTF-8, and the README says so.
- Problem `type` is `about:blank` until the project has a public domain for problem URIs.
- No HTTP client lives in the lifespan yet; it will be added with the first feature that
  needs outbound calls.
- `/health/ready` checks only PostgreSQL. Redis is not required by the API yet.

## Lessons learned

- Write the failure-path test first and break the code on purpose. The rollback test proved
  its value by failing when the `except` block was removed.
- Security tests find real bugs: the "no password in validation errors" test exposed
  Pydantic's default of echoing inputs.
- Run the real server. The duplicate uvicorn access log only showed up in manual smoke
  testing.
- Know where your exception handler runs. Starlette's 500 handler lives outside user
  middleware, so its responses skip CORS and its exception is re-raised to the server.
- `hide_parameters=True` on the engine keeps bound values out of `DBAPIError` messages
  (an integration test proved they otherwise appear in logged tracebacks). It cannot stop
  PostgreSQL itself from quoting a value in its own error text (for example
  `invalid input syntax for type integer: "..."`), which is a remaining logging risk.

## Next steps

- 01.2: CI (lock check, lint/types, unit/API, PostgreSQL 17 integration, migrations,
  OpenAPI check) and Dependabot.
- 01.3: Dockerfile and Docker Compose (API, PostgreSQL, Redis, one-shot migrations).
- 01.4: Next.js web app with a TypeScript client generated from `openapi.json`.
- 01.5: Celery worker/beat profile, compose smoke test and Stage 01 closure.
