---
title: "Never overwrite a result: immutable match revisions and dataset releases in PostgreSQL"
slug: match-revisions-and-dataset-releases
date: 2026-12-23
tags: [postgresql, sqlalchemy, alembic, data-modeling, football, concurrency]
summary: "How Futverso stores every observed state of a football match as an append-only revision published in a gapless dataset release, keeps a cheap current projection that PostgreSQL itself verifies at COMMIT, and lets standings read any stage exactly as it was published."
status: draft
---

# Never overwrite a result: immutable match revisions and dataset releases in PostgreSQL

## Context

Futverso now has a catalog (competitions, rulesets, seasons, clubs) and a competition
structure (stages, groups, participations, rounds, venues). Task 02.3a adds the matches,
the first table every later feature reads: standings, simulations, fantasy points.

Every example is fictional: country `ZZ`, invented clubs, `.example` URLs.

## The problem

A match result is not a single fact, it is a story:

- a fixture is scheduled for a Friday night, then postponed with no new date;
- it is rescheduled for a date with no kickoff time yet;
- it is played and finishes 2-1, and three days later a correction makes it 2-2;
- a different match is abandoned at 1-1 and later awarded 3-0 by the federation;
- a source re-sends the same result ten times.

The architecture rule (ADR-008) is strict: a published result is never overwritten. If
a standings table was computed from "2-1", it must be possible to recompute it exactly, even
after the correction. At the same time, the list page needs "the current state of every
match" without replaying history.

## Three tables

```mermaid
erDiagram
    dataset_release ||--o{ match_revision : publishes
    match ||--|{ match_revision : "is revised by"
    stage_membership ||--o{ match : "home / away"
```

- **`dataset_release`** is one publication. Its `version` is a gapless counter: release 1,
  2, 3, never a hole, and versions commit in order. "As of release N" is therefore a
  stable snapshot.
- **`match_revision`** is one observed state:
  - status;
  - kickoff and its precision;
  - venue;
  - regular-time goals, extra-time goals and shoot-out penalties, in separate columns;
  - whether the result counts;
  - a checksum.

  Rows are never updated or deleted.
- **`match`** is the identity (stage, round, home and away participations, leg, an
  optional import slot) plus a projection: a pointer to the latest revision and copies
  of the few columns the list sorts and filters on.

## Letting PostgreSQL say no

Application code can have bugs, and raw SQL can bypass application code. So the
database enforces the rules itself.

**Immutability.** A one-line trigger function, shared by both history tables:

```sql
CREATE FUNCTION matches_row_immutable() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% rows are immutable', TG_TABLE_NAME
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$;
```

`match` has its own guard: no DELETE, no change to the identity columns, and
`current_version` only moves forward.

**Per-row rules as CHECKs.** For example: scores are paired and non-negative, no score
before play, a finished match has goals, a finished shoot-out has a winner, and only
finished or awarded results with a score may count.

**The projection must not lie.** Copying columns into `match` is fast to read, but it
is denormalized, and a denormalized copy can drift. The pointer is a composite foreign
key to `match_revision(id, match_id)`, so it can only name a revision of the same match.
It is `DEFERRABLE INITIALLY DEFERRED`, because the first revision is inserted after its
match. On top of the key, two deferred constraint triggers re-read the row at COMMIT:

```sql
CREATE CONSTRAINT TRIGGER trg_match_projection_consistent
AFTER INSERT OR UPDATE ON match
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION matches_check_projection();
```

The function checks that the pointer names the latest revision and that the status and
kickoff copies equal it. A transaction that adds a revision without moving the pointer,
or that moves the pointer with the wrong copies, fails at COMMIT.

## Unknown kickoffs that still sort

A postponed match has no date, and a rescheduled one may have a date but no time. The
revision stores `time_precision` (`exact`, `date_only`, `unknown`), and a CHECK keeps the
columns consistent with it. To sort the list without `NULLS LAST` gymnastics, `match`
has two generated columns:

```sql
sort_on date GENERATED ALWAYS AS (COALESCE(local_date, '9999-12-31'::date)) STORED
```

`sort_at` works the same way for the kickoff time, so a date-only match sorts after the
timed matches of its day. One detail matters for migrations: the model writes the
expressions exactly as PostgreSQL prints them back, so `alembic check` sees no drift.

## One way in: `publish_release`

Every write goes through one function. It:

1. takes a transaction-level advisory lock (`pg_advisory_xact_lock`), so releases get
   gapless versions that commit in order;
2. locks the affected matches `FOR UPDATE` in id order, so two publishers cannot
   deadlock;
3. checks each update's `expected_version` and answers 409 `VERSION_CONFLICT` if someone
   else got there first;
4. drops no-op changes: a revision whose checksum equals the current one, or an
   identical fixture in an existing slot. If nothing is left, no release is created;
5. validates the rules that need context (described below);
6. writes the release, the new matches and revisions, moves the projection, and commits
   once. Either the whole release lands or nothing does.

The checksum is SHA-256 over the canonical JSON of the material fields, with the kickoff
in UTC so equal instants hash equally. `observed_at` is excluded: seeing the same thing
later is not a change.

## Rules that need context

Two kinds of rule cannot be CHECKs, because they need the previous state or the stage's
rules.

**Status machine.** A fixed table says, for example, that a `postponed` match can be
rescheduled and that a `finished` match can only become `awarded`. A release with cause
`correction` may leave the graph. Only a correction may change a published score.

**Knockout scores.** The stage's effective rules (its own ruleset override, else the
season's) say how many legs a tie has and whether it has extra time and a shoot-out.
Extra time and penalties are allowed only on a single-leg tie or on the last leg. On a
single-leg tie, extra time needs a level score, and penalties need a level score after
extra time. A one-leg final of 1-1, 0-0 in extra time and 5-4 on penalties is valid. The
same scoreline on the first leg of a two-legged tie is rejected.

The matches module reads those rules through a small read facade, `catalog.public`,
never through the catalog's repository. An AST test enforces the boundary.

## Reading the past

Standings will ask for "this stage as of release N". That is one `DISTINCT ON` query:

```sql
SELECT DISTINCT ON (r.match_id) r.*
FROM match_revision r JOIN match m ON m.id = r.match_id
WHERE m.stage_id = :stage AND r.dataset_version <= :n
ORDER BY r.match_id, r.dataset_version DESC;
```

On a fictional 20-club league (380 matches, 960 revisions) it runs in under a
millisecond. Matches first published after release N are simply absent.

## Testing concurrency without sleeping

Tests that sleep and hope are flaky. The concurrency test makes the race explicit:

1. Publisher A takes the publication lock in an open transaction.
2. Publisher B is started as a task.
3. The test polls `pg_stat_activity` until PostgreSQL reports B as waiting on a lock.
4. A publishes and commits.

B then wakes up, sees the committed version and fails with a version conflict, and the
release versions are exactly `[1, 2]`. No timing assumptions are involved, and the test
passed in three consecutive runs.

## What is next

Task 02.3b exposes the matches: `GET /matches` and `GET /matches/{id}` on the keyset
pagination contract, with the TypeScript client. Ingestion (Stage 03) and the admin CLI
(02.5) will be the first real callers of `publish_release`.
