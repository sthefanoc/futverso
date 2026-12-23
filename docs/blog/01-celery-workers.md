---
title: "Adding Celery workers to a FastAPI monolith without letting them leak into the API"
slug: celery-workers
date: 2026-12-23
tags: [celery, redis, docker-compose, python, reliability]
summary: "How Futverso adds a Celery 5.7 worker and a single beat on Redis 8: at-least-once delivery and the idempotency rule it imposes, JSON-only serialization, time limits, JSON logs with task context, a healthcheck pitfall inherited from the API image, and a Redis outage measured end to end."
status: draft
---

# Adding Celery workers to a FastAPI monolith without letting them leak into the API

## Context

Futverso is a football analytics, simulation and games platform built as a modular
monolith: a FastAPI API, PostgreSQL, a Next.js web app, and, from Stage 03 on, scheduled
ingestion jobs. The architecture decision (ADR-005) has been on paper since the start:
Redis as the broker, Celery for jobs, exactly one beat. Task 01.5a turns it into code, and
nothing more yet: no ingestion, no jobs table, no job API. The goal is a worker that
starts, proves it works and fails in predictable ways.

## Separate processes, one image

The API process never imports Celery. A unit test enforces this: it starts a fresh
interpreter, imports the app factory and the health module, and checks that `celery`,
`kombu`, `redis` and `futverso.workers` are absent from `sys.modules`. Worker and beat are
their own containers, built from the same API image with different commands:

```yaml
worker:
  <<: *worker            # same image, profile "workers", REDIS_URL, depends on redis
  command: [celery, -A, futverso.workers.celery_app, worker, --loglevel=INFO,
            --concurrency=1, --pool=prefork, --hostname=worker@%h,
            --without-gossip, --without-mingle]
```

They sit behind a Compose profile, so `make dev` stays as it was and `make dev-workers`
adds them. Stage 03 is where they become mandatory.

`celery -A futverso.workers.celery_app` needs a module attribute called `app`, but
building the app reads settings, and settings require `DATABASE_URL`. A PEP 562 module
`__getattr__` creates the app on first access, so tests and type checkers can import the
module without any environment.

## At-least-once, and why every task must be idempotent

The factory turns on the settings that make delivery at-least-once:

```python
task_acks_late=True,              # acknowledge after the task finishes
task_reject_on_worker_lost=True,  # requeue if the worker process dies
worker_prefetch_multiplier=1,     # reserve one message at a time
task_time_limit=300,
task_soft_time_limit=240,
broker_transport_options={"visibility_timeout": 3600},
```

The consequence is a rule rather than a setting: a task can run more than once for the
same message, after a worker crash, a broker disconnect or a visibility-timeout expiry. So
every task has to be idempotent. The two tasks that exist are trivially so: `ping` returns
a pong and `heartbeat` logs a line. Real tasks in Stage 03 will lean on database
constraints and the jobs table to stay idempotent.

Two other choices follow from the same reasoning:

- **JSON only.** `accept_content=["json"]`. Pickle would let any message on the broker
  execute code in the worker. A test asserts `pickle` is not accepted.
- **Visibility timeout above every time limit.** With Redis, an unacknowledged message is
  redelivered after the visibility timeout. If a task could run longer than that, a second
  copy would start while the first is still running. 3600 s against a 300 s hard limit
  leaves room.

The pool is prefork with concurrency 1 rather than `solo`, because Celery only enforces
hard time limits in the prefork pool.

## One beat, and a heartbeat to prove it

There must be exactly one beat, otherwise every scheduled entry fires once per beat. The
only entry is a heartbeat every `WORKER_HEARTBEAT_SECONDS` (300 by default) with `expires`
set to the same interval. Without `expires`, heartbeats sent while no worker runs would
pile up and all execute when one appears. With it, a stale heartbeat is discarded; the
outage test below shows exactly that.

The beat writes its schedule state to `/tmp/celerybeat-schedule`. The image runs as uid
10001 with read-only application files, and the state is disposable: losing it only
restarts the countdown.

## Logs: same format, task context, no results

Celery installs its own log handlers unless something answers the `setup_logging` signal.
Futverso answers it with the API's JSON formatter, so worker and beat lines look like API
lines. Two more signal receivers bind `task_id` and `task_name` to a context variable that
the formatter reads, and log one `task finished` line with the state and duration:

```json
{"logger": "futverso.workers", "message": "worker heartbeat", "task_id": "ca028df4-...", "task_name": "futverso.system.heartbeat"}
{"logger": "futverso.workers", "message": "task finished", "task_id": "ca028df4-...", "duration_ms": 0.19, "task_state": "SUCCESS"}
```

Celery's own success line (`Task ... succeeded in 0.006s: {...}`) includes the return
value. Results may one day hold data that should not be in logs, so the `celery.app.trace`
logger is raised to WARNING: failures are still logged, successes are not. A test sends an
argument marker through a task and asserts it appears nowhere in the output.

The worker banner is still plain text. It prints the broker and backend URLs, and Celery
masks the password in both (`redis://:**@redis:6379/0`); another test checks that against
a password-bearing URL.

## The healthcheck you inherit without asking

The API image declares a `HEALTHCHECK` that calls `http://127.0.0.1:8000/health/live`.
Every container started from that image inherits it, including a worker where nothing
listens on port 8000. Without an override, the worker would turn unhealthy and
`docker compose up --wait` would fail.

The worker overrides it with a Celery check against its own node name:

```yaml
healthcheck:
  test: ["CMD-SHELL", "celery -A futverso.workers.celery_app inspect ping --destination \"worker@$${HOSTNAME}\" --timeout 5 >/dev/null"]
  interval: 60s
  start_interval: 2s
```

The beat disabled its healthcheck in this task: it has no endpoint to ask, and the
heartbeat already proves it works. (Update, task 01.5b: Compose v2.38 on the GitHub runners
refuses `up --wait` when a container's healthcheck is disabled, so the beat now runs a
trivial `test -s /tmp/celerybeat-schedule`, which only shows that it opened its schedule
store.) The check is not free: each probe starts a Python process, measured at
about 1 s of wall time, 0.94 s of CPU and 67 MB peak memory. That is why the interval is
60 s while `start_interval` keeps the first check fast. The worker was healthy 2.1 s after
it started.

## The smoke task

`python -m futverso.cli.worker_smoke` sends `futverso.system.ping` with an echo token,
waits for the result, checks it and prints one JSON line. It exits 0 on success, 1 on a
timeout or failure and 2 on bad usage. It reports only the exception type, because broker
exceptions can include the URL, and it always calls `forget()` so no result stays in
Redis. Through Compose:

```text
$ make worker-smoke
{"task_id": "eaff5414-...", "worker_time": "2026-12-23T02:15:05.992211+00:00", "round_trip_ms": 286.52}
```

The integration tests do the same round trip against a real Redis with an in-process
worker (`celery.contrib.testing.worker.start_worker`, solo pool), on a unique queue in
database 15 so they never race a Compose worker. The three tests passed in three
consecutive runs, in 3.5 s each. CI runs them on a `redis:8` service container and fails
if they are skipped.

## Pulling the plug on Redis

The API does not use Redis, so readiness does not check it. The spec says to check the
broker only when the instance needs it. To verify, the Redis container was stopped with
the full stack and the workers running:

- `/health/ready` answered 200, both on the API and through the web proxy.
- The worker logged `Connection to broker lost. Trying to re-establish the connection...`
  and then `Cannot connect to redis://:**@redis:6379/0` with growing intervals.
- The beat logged `Couldn't apply scheduled task system-heartbeat` every 5 s.

After `docker compose start redis`, the next `make worker-smoke` succeeded 7.0 s after the
start command. Its own round trip was 6.07 s, most of it the worker's reconnect backoff.
The worker then received a heartbeat that beat had queued during the outage and logged
`Discarding revoked task`: the `expires` option did its job. `docker compose stop worker`
took 2.2 s with a warm shutdown.

## Cost

The API image grows from 206 MB to 231 MB as reported by the CI runner (298.3 MB to
335.3 MB in the local store) for Celery, kombu, billiard, redis-py and the click helpers. The worker and beat use 68 MB and 52 MB
of memory at rest.

## What is deferred

- An outbox, a jobs table and `GET /jobs/{id}`: Stage 03, with the first real jobs.
- Finite retries and a dead-letter table. Until then, a task that kills its worker every
  time would be redelivered forever.
- Redis AUTH and TLS for deployed environments. Celery's remote control commands let any
  broker client control workers, which is acceptable only while Redis listens on loopback.
- A full `docker compose up` smoke test in CI: task 01.5b.
