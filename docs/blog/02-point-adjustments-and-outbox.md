---
title: "Penalties that never overwrite history, and events that never get lost"
slug: point-adjustments-and-outbox
date: 2026-12-23
tags: [postgresql, sqlalchemy, alembic, event-sourcing, transactional-outbox, concurrency]
summary: "How Futverso records points deductions as an immutable supersede/revoke lineage inside the same dataset releases as match results, so every past table can be rebuilt, and how a transactional outbox announces each release in the same transaction that writes it."
status: draft
---

# Penalties that never overwrite history, and events that never get lost

## Context

Futverso publishes football data in numbered dataset releases. A match result is never
updated in place: every observed state is a new immutable revision, and release N always
reads the same ([the match revisions post](02-match-revisions-and-dataset-releases.md)).
Stage 04 will compute league tables "as of" any release, and Stage 03 will start feeding
data automatically.

Two things were still missing before either could start:

1. Tables are not only results. Competition bodies deduct points (an unpaid debt, an
   irregular registration) and sometimes give them back on appeal.
2. Something has to tell the standings rebuild, and later the caches, that a release
   happened.

This post covers both, implemented in task 02.4b. All the data in it is fictional.

## The problem

A deduction looks like one number per club: `points_adjustment smallint`. Then the appeal
halves it and the number is overwritten, and the table as of last month can no longer be
rebuilt. The history we promised for results would not hold for the one input that
changes most often by decision rather than observation.

Announcing a release has the classic dual-write problem. If the service commits and then
sends a message to Redis, a crash in between loses the message and the standings stay
stale forever. If it sends first and the transaction rolls back, consumers rebuild from
data that does not exist.

## Alternatives

**Adjustments.**

- *A mutable column or row per club and stage.* Simple, but it destroys history.
- *A separate history table with "valid from/to" versions.* Rows still get updated
  (closing the validity interval), and two writers can both close the same row.
- *An append-only lineage (chosen).* Every decision is a new row. An amendment or a
  revocation points at the one row it replaces. Nothing is ever updated, and "in effect
  at release V" is a query.

**Announcements.**

- *Consumers poll `max(dataset_release.version)`.* Works for one consumer, but each new
  consumer needs its own cursor and polling cadence, and there is nowhere to record a
  failed delivery.
- *Publish to the broker after commit.* The dual-write problem above.
- *A transactional outbox (chosen).* The event is a row written in the same transaction as
  the release. A relay delivers it later and records the outcome.

## Adjustments as a lineage

`point_adjustment` lives in the matches module, next to `dataset_release`, so it is
published by the same `publish_release` call and under the same advisory lock as
results:

| Column | Notes |
|---|---|
| `stage_id`, `participation_id` | composite FK to `stage_membership`: only a member of the stage |
| `action` | `apply` (with `points`) or `revoke` (no points) |
| `points` | −99 to 99, never 0 |
| `supersedes_id` | the one earlier row this one replaces |
| `effective_on`, `effective_round_id` | a ruling has a date; the round is optional |
| `dataset_version` | the release that published it |

The rules live in PostgreSQL, not only in Python:

```python
ForeignKeyConstraint(
    ["supersedes_id", "stage_id", "participation_id"],
    ["point_adjustment.id", "point_adjustment.stage_id", "point_adjustment.participation_id"],
    name="fk_point_adjustment_supersedes_lineage",
    ondelete="RESTRICT",
),
UniqueConstraint("supersedes_id"),  # each row is superseded at most once
CheckConstraint("(action = 'apply') = (points IS NOT NULL)", name="points_iff_apply"),
CheckConstraint("action <> 'revoke' OR supersedes_id IS NOT NULL", name="revoke_supersedes"),
```

The composite foreign key keeps a lineage inside one club's record in one stage: an
amendment cannot move a deduction to another club. The unique index makes the lineage
linear. Two more rules need another row, so a trigger checks them at INSERT:

```sql
SELECT action, dataset_version INTO target_action, target_version
FROM point_adjustment WHERE id = NEW.supersedes_id;
IF FOUND AND (target_action <> 'apply' OR target_version >= NEW.dataset_version) THEN
    RAISE EXCEPTION 'an adjustment supersedes only an apply row of an earlier release'
        USING ERRCODE = 'integrity_constraint_violation';
END IF;
```

A revocation cannot be "amended", and nothing supersedes a row of its own release.
Another trigger, the one result revisions already use, rejects every UPDATE and DELETE.

Reading the adjustments in effect at release V is then a single `NOT EXISTS`:

```python
later = aliased(PointAdjustment)
select(PointAdjustment).where(
    PointAdjustment.stage_id == stage_id,
    PointAdjustment.action == AdjustmentAction.APPLY,
    PointAdjustment.dataset_version <= dataset_version,
    ~exists().where(
        later.supersedes_id == PointAdjustment.id,
        later.dataset_version <= dataset_version,
    ),
).order_by(PointAdjustment.effective_on, PointAdjustment.id)
```

A deduction of 3, amended to 6 in release 5 and revoked in release 6, reads `[-3]` at
version 4, `[-6]` at version 5 and `[]` at version 6. It reads exactly that again
tomorrow.

### Conflicts

Two operators could amend the same deduction at once. Publications already serialize on
one advisory lock, so the second one waits, then sees the first one's committed row and
gets a `409 VERSION_CONFLICT`. The unique index on `supersedes_id` is the backstop if
anything ever writes without the lock. Re-importing the same decision is safe: a root row
can carry a `slot`, and an identical root in the same slot is a no-op. A different one in
that slot is a `SLOT_CONFLICT`.

## One event per release, in the same transaction

`core/events.py` holds the outbox. It is shared infrastructure: no import of any module,
no foreign key to module tables. `enqueue` only adds and flushes. `publish_release` calls
it once, right after the release row and before the rows it announces:

```python
session.add(release)
await session.flush()
# Enqueued before the rows it announces: any later failure rolls it back with them.
await _enqueue_data_changed(session, release, pending, pending_adjustments)
```

The payload says what changed, not which rows did, so its size is bounded:

```json
{"schema_version": 1, "dataset_version": 2, "cause": "manual",
 "stage_ids": ["…"], "match_revisions": 1, "point_adjustments": 1}
```

A relay claims work with `FOR UPDATE SKIP LOCKED` on a partial index of undelivered
rows, so two relays never block each other and never take the same event:

```python
select(OutboxEvent)
.where(OutboxEvent.delivered_at.is_(None), OutboxEvent.next_attempt_at <= now)
.order_by(OutboxEvent.next_attempt_at, OutboxEvent.id)
.limit(limit)
.with_for_update(skip_locked=True)
```

```text
Limit
  ->  LockRows
        ->  Index Scan using ix_outbox_event_pending on outbox_event
              Index Cond: (next_attempt_at <= '2031-09-01 00:00:00+00'::timestamp with time zone)
              Filter: (delivered_at IS NULL)
```

`mark_failed` stores an error code such as `TIMEOUT`, never a message, so nothing from a
consumer's response is persisted. A trigger lets an event change only its delivery
state, and only delivered events can be deleted. The relay task itself is deliberately
not in this change: nothing consumes events yet, and the retry, dead-letter and retention
policy belong with the first consumer.

## Tests

All tests run against a real PostgreSQL. Locally that was a throwaway PostgreSQL 16
cluster; CI runs 17.

- **Snapshots per version.** Six releases: two fixtures, both results, a −3 deduction,
  its amendment to −6 together with a score correction, then the revocation. After each
  release the test captures the as-of revisions, the as-of adjustments and a small
  derived points table (3 for a win, 1 for a draw, plus adjustments). After the last
  release it reads all six versions again. They are identical, and the points match a
  hand-written table: club A goes 0, 0, 3, 0, −3, 3.
- **Atomicity.** The test makes the second row write raise mid-publication. Afterwards
  there are zero releases, revisions, adjustments and events.
- **Concurrency without sleeps.** The tests take the publication lock in one session,
  start the second publisher, and poll `pg_stat_activity` until PostgreSQL reports it
  waiting on a lock. Then the first one commits. Two concurrent supersedes give one
  winner and one `VERSION_CONFLICT`. Two concurrent claims get disjoint events.
- **Guards through raw SQL.** UPDATE and DELETE on `point_adjustment` fail. So do
  superseding within the same release, superseding a revocation, a second superseder,
  and a lineage across clubs. Editing an event's payload, lowering `attempts`,
  re-stamping `delivered_at` and deleting an undelivered event also fail.

The 40 new tests passed in 3 consecutive runs. The full suite had 599 passed and 3
skipped (the Redis tests, which CI runs). Coverage was 99%, with `core/events.py` at
100%.

## Trade-offs

- Every publication, results and adjustments alike, still goes through one global lock.
  That keeps versions gapless and conflicts simple. It is a known bottleneck if Stage 03
  ingests many competitions at once.
- An adjustment belongs to one stage member. A season-wide penalty is recorded on the
  stage its regulation names. Goal deductions and score-less forfeits are not modelled.
- Delivery will be at least once. A relay that crashes after delivering but before
  marking will deliver again, so consumers key their work by `dataset_version`.
- Events accumulate until the relay exists. That is one small row per release.

## Next steps

- **02.5:** an admin CLI command to add adjustments, a synthetic seed and the Stage 02
  wrap-up.
- **Stage 03/04:** the Celery relay with backoff, a dead-letter state, retention of
  delivered rows, and the first consumer, which rebuilds the standings.
