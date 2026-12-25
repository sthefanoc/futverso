---
title: "Scheduled ingestion with Celery: one event loop per task, a job row as the dead letter"
slug: scheduled-ingestion
date: 2026-12-25
tags: [python, celery, postgresql, data-pipelines, football]
summary: "How Futverso runs its ingestion pipeline on a schedule: an async service inside a Celery task, a database row that counts every delivery and doubles as the dead letter, a failure classification that retries only what is transient, deterministic backoff, one lock shared with the admin CLI, and tests that prove retries without sleeping. Fictional data only."
status: draft
---

# Scheduled ingestion with Celery: one event loop per task, a job row as the dead letter

## Context

Until now, every ingestion in Futverso was started by a person. An operator ran
`ingest sync` with a feed file. The admin CLI staged the rows, reconciled them against the
canonical catalogue and printed a report. Publication stayed a separate, deliberate step
(`ingest approve`).

Task 03.6 makes the first half automatic. A Celery task, `futverso.ingestion.sync_scope`,
does what `ingest sync` does for one configured scope (a source, a season reference and a
feed file), and Celery beat can send it on a fixed interval. The feed is still the
packaged fictional CSV: there is no network fetch yet, and every source must be
synthetic. The interesting parts are not the scheduling itself, but what happens when a
job runs twice, fails, or kills its worker.

## Why `asyncio.run` per task

The ingestion services are async SQLAlchemy code, shared with the API and the CLI. The
original worker ADR said "synchronous SQLAlchemy, no event loop in workers". Rewriting the
services in a sync flavour would fork the code path that the CLI, the tests and the smoke
test all exercise, so the owner approved an amendment instead: one `asyncio.run()` per
task invocation.

Inside that loop the task creates its own engine and disposes of it however the task ends:

```python
@asynccontextmanager
async def task_session(settings: Settings) -> AsyncGenerator[AsyncSession]:
    engine = create_engine_from_settings(settings)
    try:
        async with AsyncSession(bind=engine, expire_on_commit=False) as session:
            yield session
    finally:
        await engine.dispose()
```

No pooled connection outlives the loop that created it, which is the usual trap with
async engines in prefork workers. At a 15-minute cadence the cost of a new connection per
task is irrelevant.

## The job row as the dead letter

Celery results live in Redis for an hour and are not a source of truth. The durable record
is a new table in `core`, `job_run`, with one row per Celery message. The message id
(`task_id`) is unique, and Celery keeps it across retries, so every delivery of the same
message lands on the same row.

The first thing a delivery does is count itself, in one upsert, and commit:

```sql
INSERT INTO job_run (task_name, task_id, job_key, status, attempts, max_attempts, actor)
VALUES (:name, :task_id, :key, 'running', 1, :max_attempts, :actor)
ON CONFLICT (task_id) DO UPDATE
   SET attempts = least(job_run.attempts + 1, job_run.max_attempts + 1),
       status = 'running', error_code = NULL, updated_at = now()
 WHERE job_run.status IN ('running', 'retrying')
RETURNING *;
```

Three cases fall out of that statement:

- **A new message** inserts attempt 1.
- **A retry, or a redelivery after a crash,** increments `attempts`. If the counter goes
  past `max_attempts`, the message has killed its worker every time: it is recorded as
  `dead` with `ATTEMPTS_EXHAUSTED` and never run again. That closes the "poison message"
  debt that `acks_late` and `reject_on_worker_lost` opened in Stage 01.
- **A redelivery of a finished message** matches no row (the `WHERE` filters terminal
  statuses), so the task returns the stored outcome with `duplicate: true` and writes
  nothing.

`dead` is the logical dead letter: a row with an error code, visible in `ingest report`,
plus one ERROR log line ("ingestion job dead-lettered") that is the alert for now. A
trigger keeps the row honest: no deletes, no identity changes, `attempts` never goes down,
and a finished job is final.

## Classifying failures

Retrying everything is how a bug turns into a storm of identical failures. The task
retries only what can get better by waiting:

| Raised | Outcome | Code |
|---|---|---|
| nothing | `succeeded` | — |
| `RunInProgressError` | `skipped` | `RUN_IN_PROGRESS` |
| provider error marked `retryable` | retry | `SOURCE_UNAVAILABLE` |
| `OperationalError`, `InterfaceError`, `OSError` | retry | `DATABASE_UNAVAILABLE` |
| `SoftTimeLimitExceeded` | retry | `TIME_LIMIT` |
| any other domain error | `dead` | its code |
| anything else | `dead` | `INTERNAL_ERROR` |

```python
def classify(exc: BaseException) -> Outcome:
    if isinstance(exc, RunInProgressError):  # the holder is doing the work already
        return Outcome("skipped", exc.code)
    if isinstance(exc, IngestionSourceError):
        return Outcome("retry" if exc.retryable else "dead", exc.provider_code)
    if isinstance(exc, AppError):
        return Outcome("dead", exc.code)
    if isinstance(exc, OperationalError | InterfaceError | OSError):
        return Outcome("retry", "DATABASE_UNAVAILABLE")
    if isinstance(exc, SoftTimeLimitExceeded):
        return Outcome("retry", "TIME_LIMIT")
    return Outcome("dead", "INTERNAL_ERROR")
```

Making this work needed one small change in the service. The provider contract already
had a `retryable` flag (`True` only for "source unavailable"), but the service converted
provider errors into `IngestionSourceError` and dropped it. It now passes it on.

An unexpected exception is recorded as `INTERNAL_ERROR`, and the log line carries the
exception type only. Driver messages can quote input values or URLs, so they never reach
the row or the logs.

## Deterministic backoff

```python
def backoff_seconds(attempt: int) -> int:
    return min(600, 30 * 2 ** (attempt - 1))  # 30, 60, 120, ... at most 10 minutes
```

With the default of three retries, a job makes four attempts over about three and a half
minutes and then gives up. There is no jitter on purpose. Today there is one worker and
one synthetic feed, so nothing can stampede. Jitter, `Retry-After` and quota handling
arrive with the HTTP provider harness (03.7), where they mean something. Deterministic
numbers are also easy to assert in a test.

## One lock for every caller

The ingestion service already serializes runs of a scope with a PostgreSQL advisory
try-lock on a dedicated connection. The task reuses it and adds nothing. No Redis lock is
added, because the CLI does not know about Redis and a second lock would be a second
source of truth. When a person runs `ingest sync` while a scheduled job is due, one of them
gets `RUN_IN_PROGRESS` straight away. For the job that is `skipped`, not a retry: the
holder is already doing the work, and the next tick catches up.

Overlap from beat itself is handled by `expires`:

```python
schedule[f"ingest-sync:{scope.source}:{scope.season_ref}"] = {
    "task": "futverso.ingestion.sync_scope",
    "schedule": every,
    "kwargs": scope.model_dump(),
    "options": {"expires": every},  # a tick queued while the worker was busy is dropped
}
```

## Idempotent at three levels

1. **Message:** the `job_run` row per `task_id` turns a redelivered, finished message into
   a no-op.
2. **Staging:** a sync compares each record with the latest staged checksum, so an
   unchanged feed stages 0 records (`records_unchanged` equals the row count).
3. **Reconcile:** a reconciliation with nothing new writes nothing.

So an enabled schedule over unchanged data costs one `ingestion_run` row and one `job_run`
row per tick, and nothing else. Retention of those rows is now a debt item.

## Never publishing

The task stops at "reconciled". The orchestration module it calls,
`modules/ingestion/scheduled.py`, imports neither Celery, nor the workers, nor the
publication code. A unit test reads its imports to check that. The integration test and
the compose smoke test both check that no dataset release appears. Publishing data that
people will read stays a human decision.

The same module now also serves `ingest sync`. The CLI and the worker run one code path,
and the CLI's output only gained `run.created_by`.

## Testing retries without sleeping

Celery's eager mode re-applies a retried task synchronously and ignores the countdown, and
it keeps the `task_id`. So a unit test can replace the async body with a script of
outcomes and watch the loop:

```python
fake = FakeExecute(_retrying(1), _retrying(2), {"job_id": "j-1", "status": "succeeded"})
monkeypatch.setattr(ingestion, "execute", fake)
result = ingestion.sync_scope.apply(kwargs=KWARGS, task_id="task-1").get()
assert result["status"] == "succeeded"
assert [call["task_id"] for call in fake.calls] == ["task-1"] * 3
```

The PostgreSQL integration tests run the real task the same way. They are plain `def`
tests, because the task calls `asyncio.run` and that cannot be nested inside
pytest-asyncio's loop. Each case is deterministic:

- **A busy scope:** the test holds the scope's advisory lock on its own psycopg
  connection, runs the job (`skipped`, no run row), and releases the lock. Nothing waits
  and nothing races.
- **A transient failure:** a provider that raises "source unavailable" on its first page,
  with `INGEST_SYNC_MAX_RETRIES=2`, gives three failed runs and a `dead` job.
- **A poison message:** the test inserts a `running` row that is already at its maximum.
  The next delivery is `dead` with `ATTEMPTS_EXHAUSTED`, and the provider factory (which
  would fail the test) is never called.

Every list assertion has an explicit `ORDER BY` or compares sets.

## What the smoke test proves

The compose smoke test keeps the schedule off. Turning it on would race the deterministic
CLI checks on the same scope. Instead, it adds these steps after the existing ones:

- beat's schedule is exactly `system-heartbeat`;
- `ingest_job` sends the task through Redis to the prefork worker and waits:
  `succeeded`, one attempt, 0 staged and 6 unchanged, because the CLI already staged that
  scope. The worker logs the job id in its "ingestion job finished" line;
- `ingest report` shows that job first in `jobs`, and `run.created_by` is
  `worker:ingest-schedule`;
- the public API still reports `dataset_version` 13;
- a job for `no-such-source` exits 1 with `dead`, `UNKNOWN_SOURCE` after one attempt, and
  the dead-letter line is in the logs.

The worker and beat now also wait for `migrate` in Compose. A task that writes to the
database must not start before the schema exists.

## What's next

03.7 brings the HTTP provider harness against a fictional `.example` provider: timeouts,
retries with jitter, `Retry-After`, and a `backfill` command. Match-day windows and a
crontab schedule wait for the first real source (03.8), when there is a calendar worth
following.
