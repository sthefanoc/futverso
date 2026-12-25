# ADR-005: Redis as broker, Celery for background jobs, a single beat

- Status: Accepted (amended by 03.6)
- Date: 2026-12-23

## Amended by 03.6

[ADR-027](ADR-027-scheduled-ingestion-jobs.md) (scheduled ingestion, 2026-12-25; its
decisions are pending owner confirmation before merge; the `asyncio.run()` rule itself was
approved by the owner on 2026-12-24) changes three points below:

- **Databases in workers** is replaced by: a task that needs PostgreSQL runs its async work
  in **one `asyncio.run()` per task invocation**; inside it, `workers/db.py` creates an
  async engine from the settings, yields **one session per task** and always disposes the
  engine. The domain services stay async and are shared with the API and the admin CLI.
- **Poison messages** (Consequences) are resolved for database tasks: the `attempts`
  counter of the `job_run` row ends a message that keeps killing its worker as `dead`
  (`ATTEMPTS_EXHAUSTED`) after `max_attempts + 1` deliveries; transient failures retry a
  bounded number of times, everything else is dead-lettered at once.
- **`job_id`** is now in use: it is the `job_run` id, logged by the ingestion task. Durable
  job state is `job_run`; results still expire after one hour. In Compose the worker and
  beat wait for `migrate`.

## Context

[docs/00-architecture.md §2](../00-architecture.md) lists ADR-005: Redis for cache and
broker, Celery for jobs with a single beat. Workers are processes separate from the API,
delivery is at-least-once, so every job must be idempotent, and workers may use synchronous
SQLAlchemy without an artificial event loop. [docs/01-setup.md](../01-setup.md) step 5
allows the worker and beat to stay optional Compose profiles until Stage 03 and asks for a
smoke job with no external effect. The outbox, the jobs table, `GET /jobs/{id}`, finite
retries and the logical dead-letter belong to Stage 03
([docs/03-ingestion.md](../03-ingestion.md)).

## Decision

- **Redis 8 is the Celery broker and result backend**, both from `REDIS_URL` (a
  `SecretStr`, unwrapped only in `create_celery_app`). A Redis cache in the API comes later,
  if needed.
- **Celery 5.7** (`celery[redis]`; versions in
  [ADR-011](ADR-011-reproducible-builds-and-runtime-versions.md)). Code lives in
  `apps/api/src/futverso/workers/` (`celery_app.py`, `tasks.py`, `scheduler.py`,
  `signals.py`). The API process never imports it; a test enforces that.
- **Configuration** (`create_celery_app`):

  | Setting | Value | Why |
  |---|---|---|
  | `task_serializer`, `result_serializer` | `json` | no code execution on deserialization |
  | `accept_content`, `result_accept_content` | `["json"]` | pickle is never accepted |
  | `task_acks_late`, `task_reject_on_worker_lost` | `True` | at-least-once: a message is acknowledged after the task finishes and requeued if the worker process dies |
  | `worker_prefetch_multiplier` | `1` | a worker reserves one message at a time |
  | `task_time_limit` / `task_soft_time_limit` | 300 s / 240 s | bounded tasks; tasks may override |
  | `broker_transport_options.visibility_timeout` | 3600 s | Redis redelivers an unacknowledged message after this; must stay above every task's time limit |
  | `result_expires` | 3600 s | results are disposable |
  | `timezone` / `enable_utc` | `UTC` / `True` | |
  | `broker_connection_retry_on_startup`, `worker_cancel_long_running_tasks_on_connection_loss` | `True` | explicit (silences pending deprecations); tasks running when the broker connection drops are cancelled and redelivered |
  | `worker_hijack_root_logger` | `False` | logging is ours (below) |

- **Idempotency is mandatory for every task.** Redelivery happens after a worker crash, a
  broker connection loss or a visibility-timeout expiry. Task names follow
  `futverso.<module>.<action>`; arguments are JSON values.
- **Exactly one beat process.** Its schedule state file lives in `/tmp` inside the
  container and is disposable (losing it only restarts the interval countdown). The only
  entry is `futverso.system.heartbeat` every `WORKER_HEARTBEAT_SECONDS` (default 300 s)
  with `expires` equal to the interval, so heartbeats queued while no worker runs are
  discarded.
- **Smoke task:** `futverso.system.ping(echo)` returns `{pong, echo, task_id,
  worker_time}` with no I/O; `python -m futverso.cli.worker_smoke` sends it and waits.
- **Pool:** prefork with `--concurrency=1` locally (hard time limits are only enforced by
  the prefork pool).
- **Databases in workers:** *(superseded by the 03.6 amendment above)* when a task needs
  PostgreSQL (Stage 02/03) it uses its own synchronous SQLAlchemy engine (psycopg 3), one
  session per task with commit/rollback in the task, and no `asyncio.run`.
- **Logging:** worker and beat use the API's JSON formatter (`setup_logging` receiver).
  Lines emitted inside a task carry `task_id` and `task_name`; a `task finished` line
  records state and duration. Task arguments and results are never logged: the
  `celery.app.trace` logger (whose success line includes the return value) is raised to
  WARNING. `job_id` is reserved for the Stage 03 jobs table. Celery's startup banner is
  plain multi-line text; it masks passwords in the broker and backend URLs.
- **Readiness stays DB-only.** The spec checks the broker only when the instance requires
  it, and the API does not use Redis, so `/health/ready` is unaffected by a Redis outage.
- **Compose:** `worker` and `beat` belong to the optional profile `workers`
  (`make dev-workers`), reuse the API image, and override its HTTP healthcheck
  ([ADR-015](ADR-015-container-images-and-local-stack.md)).

## Consequences

- **Poison messages:** a task that kills its worker process every time is requeued
  forever (`reject_on_worker_lost`). Stage 03 adds finite retries and a dead-letter table
  (resolved by 03.6 for database tasks: see the amendment).
- **Remote control:** Celery's broadcast commands (used by `inspect ping`) let any client
  of the broker control workers. Acceptable while Redis is password-less on loopback only;
  deployed environments need Redis AUTH and TLS (`rediss://`).
- Results are kept for one hour only and are not a source of truth; durable job state is
  the Stage 03 jobs table.
- The API image grows by Celery and its dependencies (about 37 MB locally); worker and
  beat reuse it, so there is still one Python image.
- The worker healthcheck starts a Python process (about 1 s of CPU per probe), so its
  interval is 60 s.

## Alternatives considered

- **RQ, Dramatiq:** smaller, but without Celery's scheduler (beat) and with fewer of the
  delivery controls above.
- **arq:** asyncio-based; rejected by the "no artificial event loop in workers" rule.
- **Valkey instead of Redis:** the owner chose Redis 8 (task 01.3).
- **Jobs API and outbox now:** no Stage 01 criterion needs them; deferred to Stage 03.

## References

- [docs/00-architecture.md §2, §3, §4, §7](../00-architecture.md)
- [docs/01-setup.md](../01-setup.md), steps 5 and 6
- [docs/03-ingestion.md](../03-ingestion.md)
