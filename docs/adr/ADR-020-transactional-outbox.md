# ADR-020: Transactional outbox in `core` (relay deferred)

- Status: Accepted
- Date: 2026-12-23

## Context

[00-architecture.md §3](../00-architecture.md) asks modules to announce revisions through
a persistent outbox, and §4 places `core/events.py` in the shared kernel. Every
publication changes data that other parts recompute or cache: standings (Stage 04),
analytics (Stage 05) and API caches. Sending a message to Redis after the commit loses it
when the process dies in between; sending it before the commit announces data that may
roll back.

Nothing consumes these events yet. The relay, its schedule, the dead-letter handling and
the consumers have to be designed with their first consumer (Stages 03 and 04).

## Decision

- **Table in `core`.** `outbox_event` is defined in `futverso/core/events.py`, with no
  foreign key to module tables and no import of a module (a unit test checks that `core`
  never imports `futverso.modules`). `aggregate_type`/`aggregate_id` name the subject;
  `dataset_version` is a plain column.
- **Same transaction.** `events.enqueue(session, ...)` adds and flushes, never commits.
  `publish_release` enqueues exactly one `data.changed` event per release, right after
  the release row and before the revisions and adjustments, so any later failure rolls
  the event back with them. A no-op publication writes no release and no event.
- **Bounded payload.** `{schema_version: 1, dataset_version, cause, stage_ids (sorted),
  match_revisions, point_adjustments}`: counts and stage ids, never a list of rows.
  Consumers read the data as of `dataset_version`. A CHECK caps the payload at 64 KiB.
- **Claim and acknowledge.** `claim_pending(limit, now)` selects undelivered events due at
  `now`, ordered by `(next_attempt_at, id)`, `FOR UPDATE SKIP LOCKED`, through the partial
  index `ix_outbox_event_pending`. Concurrent relays get disjoint sets and never wait for
  each other. `mark_delivered` stamps `delivered_at`; `mark_failed` increments `attempts`,
  sets the next attempt and stores an error code (never a message, so nothing from a
  consumer's response is persisted).
- **Guard.** A trigger lets an event change only its delivery state: `attempts` only
  upwards, `next_attempt_at`, `last_error`, and `delivered_at` once. Only delivered
  events can be deleted (a later retention job).
- **At least once.** A relay that crashes after delivering and before `mark_delivered`
  delivers again: consumers must be idempotent (keyed by `dataset_version`).
- **No relay yet.** No Celery task, schedule or consumer ships in 02.4b, and no endpoint.

## Consequences

- Publishing and announcing are atomic; tests show zero releases, revisions, adjustments
  and events after a failure in the middle of a publication.
- Events accumulate until the relay exists (one row per release, small).
- Stage 03/04 adds: the Celery relay task and its beat schedule, a retry and backoff
  policy, a dead-letter state after N attempts, retention of delivered rows, and the
  first consumer (the standings rebuild).
- Ordering is per `next_attempt_at`, not strict: a retried event can be delivered after a
  later one. Consumers compare `dataset_version`, not arrival order.
