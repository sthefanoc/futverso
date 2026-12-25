# ADR-027: Scheduled ingestion jobs: job_run, finite retries and the dead letter

- Status: Accepted (amended by 03.7a and 03.8b). The ten decisions below were approved by the owner on 2026-12-25
  (the recommended defaults of the 03.6 plan).
- Date: 2026-12-25

## Amended by 03.8b

[ADR-031](ADR-031-openfootball-adapter.md): the worker stays synthetic. Its CSV provider
declares `synthetic`, so a real source in `INGEST_SYNC_SCOPES` is refused before any read
(`PROVIDER_SOURCE_MISMATCH`, dead-lettered after one attempt).

## Amended by 03.7a

[ADR-028](ADR-028-http-provider-harness-and-backfill.md) (the HTTP harness; its decisions
were approved by the owner on 2026-12-25) changes two points below:

- **Classification:** `SOURCE_TIMEOUT` and `SOURCE_RATE_LIMITED` retry like
  `SOURCE_UNAVAILABLE`; `HOST_NOT_ALLOWED`, `HTTP_NOT_CONFIGURED`, `UNEXPECTED_REDIRECT`,
  `SOURCE_UNAUTHORIZED`, `SOURCE_NOT_FOUND`, `SOURCE_REJECTED_REQUEST`,
  `RESPONSE_TOO_LARGE` and `REQUEST_BUDGET_EXHAUSTED` are `dead` on the first attempt.
- **Backoff:** a provider error's `Retry-After` stretches the countdown:
  `min(600, max(backoff_seconds(n), ceil(retry_after_s)))`. Without one it is unchanged.
  The job backoff itself stays deterministic; the jitter lives in the harness.

## Context

Stage 03 asks for scheduled ingestion: "Celery retries finitos, dead-letter lógico no DB,
alerta" ([docs/03-ingestion.md](../03-ingestion.md) §Fluxo). The pieces exist: the
ingestion run service and reconciliation (ADR-022, ADR-023) are async, idempotent by
checksum and serialized per scope by a PostgreSQL advisory lock; the Celery worker and a
single beat run with `acks_late` and `reject_on_worker_lost` (ADR-005). ADR-005 left three
debts for this task: a task that kills its worker is requeued forever, the worker opens no
database session and does not wait for migrations, and the "synchronous SQLAlchemy, no
`asyncio.run`" rule does not fit the async services (the owner approved one
`asyncio.run()` per task invocation on 2026-12-24).

## Decision

### Owner decisions (approved by the owner on 2026-12-25)

1. **Dead letter in a generic `job_run` table** in `core/jobs.py`, with no foreign key to
   module tables (like the outbox, ADR-020). It is the "Stage 03 jobs table" of ADR-005 and
   gives `job_id` its meaning. Failures before a run exists (unknown source, refused feed,
   busy lock) are recorded too.
2. **Retry policy:** `INGEST_SYNC_MAX_RETRIES=3` (4 attempts), backoff
   `min(600, 30·2^(n-1))` seconds (30, 60, 120), no jitter.
3. **Only transient failures are retried:** a provider error with `retryable=True`,
   `OperationalError`, `InterfaceError` or `OSError`, and `SoftTimeLimitExceeded`. Every
   other domain error and every unexpected exception is `dead` on the first attempt;
   an unexpected one is recorded as `INTERNAL_ERROR` without its message.
4. **A busy scope lock is `skipped`** with `RUN_IN_PROGRESS`, not retried: the holder is
   doing the work and the next tick catches up.
5. **One fixed interval** `INGEST_SYNC_INTERVAL_SECONDS` (default 900, 60 to 86400) for all
   scopes; `INGEST_SCHEDULE_ENABLED=false` by default everywhere, Compose included;
   enabling it needs a non-empty `INGEST_SYNC_SCOPES`.
6. **The smoke test triggers the job** through the broker (`ingest_job`) and proves beat
   has no ingestion entry by default; it never turns the schedule on (it would race the
   deterministic CLI sync checks).
7. **Reconcile after every successful sync**, as `ingest sync` does. The optional
   `INGEST_SYNC_RECONCILE` switch of the plan is not implemented (size budget); reconcile
   always runs.
8. **This ADR plus an amendment block in ADR-005** for database access from workers.
9. **A separate trigger entry point**, `python -m futverso.cli.ingest_job` (a broker
   client modelled on `worker_smoke`), so the admin CLI stays database-only.
10. **The scheduler actor is `worker:ingest-schedule`**, written to
    `ingestion_run.created_by` and to the reconcile actor; `ingest_job --actor` overrides it.

### Task contract

- Name `futverso.ingestion.sync_scope`, queue `default`, `acks_late`, result kept (one
  hour, ADR-005). Kwargs (JSON): `{"source": slug, "season_ref": ref, "file": name,
  "actor": handle | null}`, validated by `ScheduledScope` (`core/config.py`) and the
  actor pattern. Invalid kwargs return `{"status": "rejected", "error_code":
  "INVALID_JOB_ARGUMENTS"}` and write nothing: without a valid key nothing can be recorded.
- One delivery is one `asyncio.run()`: `workers/db.py` creates an engine from the
  settings, yields one session and always disposes the engine.
- `modules/ingestion/scheduled.py` holds the Celery-free orchestration shared with
  `ingest sync`: resolve the feed (`FILE_NOT_ALLOWED` before any query), look up the source
  by slug (`UNKNOWN_SOURCE`), build `SyntheticCsvProvider`, `service.sync`, then
  `reconcile` when the run succeeded.
- The result holds ids, statuses and counters only: `task_id`, `job_id`, `status`,
  `attempts`, `error_code`, `run`, `reconciliation`. `dead` is returned, not raised, so a
  waiting caller reads it.

### Classification

| Raised | Outcome | `error_code` |
|---|---|---|
| nothing | `succeeded`; `result` = run and reconcile reports | — |
| `RunInProgressError` | `skipped` | `RUN_IN_PROGRESS` |
| `IngestionSourceError`, `retryable` | retry | the provider code (`SOURCE_UNAVAILABLE`) |
| `OperationalError`, `InterfaceError`, `OSError` | retry | `DATABASE_UNAVAILABLE` |
| `SoftTimeLimitExceeded` | retry | `TIME_LIMIT` |
| any other `AppError` (a non-retryable source error included) | `dead` | its code, or the provider code |
| any other exception | `dead` | `INTERNAL_ERROR` (the log has `error_type` only) |

A retry outcome on the last attempt is `dead` with the same code. Typical dead codes:
`UNKNOWN_SOURCE`, `FILE_NOT_ALLOWED`, `SOURCE_NOT_ENABLED`, `SOURCE_USAGE_NOT_PERMITTED`,
`INVALID_SCHEMA`, `INVALID_CURSOR`, `INGESTION_CONFLICT`. `UNKNOWN_SOURCE` is the code the
CLI already reported; it is now the domain error `UnknownSourceError`
(an `UnknownReferenceError`).

### Backoff

`backoff_seconds(n) = min(600, 30 * 2 ** (n - 1))` after attempt `n`, passed to
`self.retry(countdown=..., max_retries=max_attempts - 1, expires=None)`; the retry keeps the
`task_id`. `expires=None` matters: a retry would otherwise inherit the beat tick's absolute
expiry and be revoked unrun once the backoff passes it, leaving the job `retrying`.
Deterministic on purpose: jitter, `Retry-After` and quota handling belong to the HTTP
harness (03.7). The visibility timeout (3600 s) stays above the time limits (300 s) and the
largest countdown (600 s).

### Locks and idempotency

- **One lock for every caller:** sync and reconcile take the existing session-level
  advisory try-lock of the scope (`service.scope_lock`), shared with the admin CLI. No
  Redis lock. A CLI command may slip in between a job's sync and reconcile; both are
  idempotent, so that is harmless.
- **Beat overlap:** each entry has `expires` equal to the interval, so ticks queued while
  the worker was busy or down are dropped. There is exactly one beat (ADR-005).
- **Message:** one `job_run` row per `task_id`. `begin_attempt` is one upsert,
  committed before any work: the first delivery inserts `running` with attempt 1; a
  retry or a redelivery of an open row increments `attempts` (capped one past
  `max_attempts`); a terminal row is never reopened, so a redelivery after the end is a
  no-op (`duplicate: true`) that writes no run. A redelivery of a `running` row (its worker
  died) runs again; the service fails the stale run as `INTERRUPTED`.
- **Poison messages:** when `attempts` exceeds `max_attempts` the job ends `dead` with
  `ATTEMPTS_EXHAUSTED` without running, so a message that keeps killing its worker stops
  after `max_attempts + 1` deliveries.
- **Data:** staging compares the latest checksum and reconcile writes nothing when nothing
  changed; a repeated tick adds one `ingestion_run` (0 staged) and one `job_run`.

### job_run and its guard

Columns, CHECKs and index in [docs/data-model.md](../data-model.md#jobs-task-036-revision-17eccb739232).
The guard trigger `trg_job_run_guard` (`core_job_run_guard`, SQLSTATE 23000) refuses
DELETE, any change of the id, task, key, actor, `max_attempts` or `started_at`, a decrease
of `attempts`, and any change of a terminal row. The helpers never commit.

### Configuration

`INGEST_SCHEDULE_ENABLED` (false), `INGEST_SYNC_SCOPES` (JSON list of
`{source, season_ref, file}`, at most 20, unique by source and season, `file` a plain
`.csv` name resolved inside `INGEST_FILES_DIR`), `INGEST_SYNC_INTERVAL_SECONDS` (900) and
`INGEST_SYNC_MAX_RETRIES` (3). Errors never echo values. Beat entries are named
`ingest-sync:{source}:{season_ref}`. In Compose the worker and beat pass these through
(defaults off) and now wait for `postgres` healthy and `migrate` completed.

### Never publish

The task stages and reconciles only. `scheduled.py` imports neither Celery, the workers,
`publish` nor `matches`; a unit test checks the imports, and the integration test and the
compose smoke check that no `dataset_release` is added. `ingest approve` stays manual.

### Observability

Logger `futverso.workers` (JSON, with `task_id` and `task_name`): `ingestion job started`
(`job_id`, `job_key`, `attempt`), `ingestion job attempt failed` (`error_code`,
`error_type`), `ingestion job retry scheduled` (`retry_in_s`), `ingestion job finished`
(`run_id` and record counters) and `ingestion job dead-lettered` at ERROR, the alert.
Never a file path, a URL, a value or an exception message. `ingest report` lists the
scope's last five jobs and the run's `created_by`.

## Consequences

- Each tick adds one `ingestion_run` and one `job_run` row; there is no retention yet.
- No match-day windows or crontab: one fixed interval until a real source exists (03.8).
- A dead job needs a manual trigger again (`ingest_job`, or the next tick); there is no
  requeue command and no `GET /jobs/{id}`.
- Alerting is the ERROR log line only.
- `SoftTimeLimitExceeded` can interrupt the event loop's own cleanup; the connection (and
  the advisory lock with it) is then released when the process ends.
- One engine per invocation costs one connection setup per task, plus the scope lock's
  dedicated connection; fine at a 15-minute cadence.

## Alternatives considered

- **A Redis lock per scope:** a second source of truth beside the advisory lock that the
  CLI already honours.
- **`autoretry_for`:** retries by exception type only, without the attempts counter, the
  dead-letter row or the skip of a busy scope.
- **Synchronous SQLAlchemy in the worker:** the ingestion services are async; duplicating
  them, or running them through a sync facade, would fork the code path.
- **A dead-letter queue in Redis:** not durable, invisible to `ingest report`, and
  results already expire after an hour.

## References

- [ADR-005](ADR-005-redis-celery-jobs-single-beat.md) (amended by this task)
- [ADR-020](ADR-020-transactional-outbox.md), [ADR-022](ADR-022-ingestion-contract-runs-and-staging.md),
  [ADR-023](ADR-023-reconciliation-and-quarantine.md)
- [docs/03-ingestion.md](../03-ingestion.md)
