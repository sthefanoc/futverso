---
title: "A licence gate in the database: source provenance for football data"
slug: source-provenance-and-licence-gate
date: 2026-12-23
tags: [postgresql, sqlalchemy, alembic, data-licensing, provenance, concurrency]
summary: "How Futverso records where every observation came from, what its licence allows, and refuses to publish a match result from a source that was not approved, with the rules enforced by PostgreSQL triggers and a row lock that makes licence reviews and publications serialize."
status: draft
---

# A licence gate in the database: source provenance for football data

## Context

Futverso stores every observed state of a match as an immutable revision, published in a
gapless dataset release ([previous post](02-match-revisions-and-dataset-releases.md)).
Stage 03 will connect real data sources. None of them is licensed yet, and the
architecture is explicit: an import or publication that the licence does not allow must be
blocked. Task 02.4a builds that gate before any real data exists, and tests it with
synthetic data only.

Every example here is fictional: invented clubs and sources, `.example` URLs.

## The problem

Football data comes with strings attached. One dataset may be stored but not shown;
another may be shown but not redistributed; an API's terms may forbid training models or
running a fantasy game on it. Terms change, and a source that was fine last month can be
rejected after a review. Three things follow:

- every published fact needs a pointer to the observation it came from;
- the decision "may we publish this?" must be taken from the source's *current* licence,
  at the moment the data becomes public;
- a licence review and a publication must not race: a publication that started before a
  rejection must not commit after it unnoticed.

## Three tables

```mermaid
erDiagram
    source ||--o{ source_record : "observed"
    source ||--o{ external_mapping : "names"
    source_record |o--o{ match_revision : "is published as"
```

- `source` holds the licence review: a status (`pending`, `approved`, `rejected`) and six
  booleans, one per use (`allows_storage`, `allows_display`, `allows_redistribution`,
  `allows_derived`, `allows_ml`, `allows_fantasy`).
- `source_record` is one raw observation: a type, the source's own id, a SHA-256
  checksum of the canonical JSON and, if the licence allows storage, the payload itself.
- `external_mapping` maps a source's id to Futverso's own id, after a person reviews it.

Two existing tables gain one nullable column each: `club_alias.source_id` and
`match_revision.source_record_id`. Both are expand-only: nothing already stored changes.

## Rules PostgreSQL enforces

Some rules are CHECK constraints. A use is allowed only on an approved source:

```sql
CHECK (licence_status = 'approved' OR NOT (allows_storage OR allows_display
       OR allows_redistribution OR allows_derived OR allows_ml OR allows_fantasy))
```

A synthetic source may only point at the reserved `.example` domain, so test data can
never pretend to be a real provider.

Other rules need the previous row, so they are `BEFORE UPDATE OR DELETE` triggers that
raise SQLSTATE 23000. The interesting one is the record guard: a record is never deleted
and never edited, except for one operation, the purge of its payload.

```sql
IF (NEW.id, NEW.source_id, NEW.record_type, NEW.external_id, NEW.checksum,
    NEW.acquired_at, NEW.reference_uri, NEW.created_at)
   IS DISTINCT FROM
   (OLD.id, OLD.source_id, OLD.record_type, OLD.external_id, OLD.checksum,
    OLD.acquired_at, OLD.reference_uri, OLD.created_at)
   OR OLD.payload IS NULL OR NEW.payload IS NOT NULL
   OR OLD.payload_purged_at IS NOT NULL OR NEW.payload_purged_at IS NULL THEN
    RAISE EXCEPTION 'a source_record only allows purging its payload'
        USING ERRCODE = 'integrity_constraint_violation';
END IF;
```

After a purge the checksum stays, so Futverso can still prove what it saw without
keeping it. The tests drive every guard through raw SQL with psycopg and assert the
SQLSTATE: deleting a record, changing its checksum, replacing its payload, purging twice
and "un-purging" all fail with 23000, and a purge succeeds once.

Mappings follow a small lifecycle (`proposed → confirmed | rejected`,
`confirmed → retired`), and a partial unique index allows one active mapping per key:

```python
Index(
    "uq_external_mapping_source_id_entity_type_external_id",
    "source_id", "entity_type", "external_id",
    unique=True,
    postgresql_where=text("status IN ('proposed', 'confirmed')"),
)
```

Rejected and retired rows stay as history, and the key is free for a new proposal.

## The gate inside `publish_release`

Publication already takes a transaction-level advisory lock and then locks the matches it
changes, in id order. The gate adds a third step: it loads the cited records joined to
their sources and share-locks the sources.

```python
select(SourceRecord.id, Source.id, Source.licence_status,
       Source.allows_storage, Source.allows_display)
.join(Source, Source.id == SourceRecord.source_id)
.where(SourceRecord.id.in_(set(record_ids)))
.order_by(Source.id, SourceRecord.id)
.with_for_update(read=True, of=Source)
```

If a record is unknown the release fails with `UNKNOWN_REFERENCE`; if its source is not
approved for both storage and display it fails with `SOURCE_USAGE_NOT_PERMITTED`. The whole
release is refused, and an ingestion release must cite a record on every change.

A no-op change (the same state as the current revision) writes nothing, so it does not
link its record either. The record id is deliberately left out of the revision checksum:
the same result reported by a second source is the same result.

## Reviews and publications serialize

A licence review locks the source row `FOR UPDATE`, which conflicts with `FOR SHARE`:

- a review started during a publication waits for it to commit, and then rejects the
  source; what was published stays published;
- a publication started during a review waits for the review, and PostgreSQL re-reads the
  locked row after the wait, so the publication sees the new status and is refused.

The lock order is the same everywhere (publication lock, matches by id, sources by id),
so the two can never deadlock.

The concurrency tests are deterministic, with no sleeps. One session takes its lock in an
open transaction; the other is started as an asyncio task; the test polls
`pg_stat_activity` until the second session's `wait_event_type` is `Lock`; then the first
finishes and commits.

```python
locked = await public.lock_publishable_records(publisher, [record_id])  # FOR SHARE
waiting = asyncio.create_task(_reject(reviewer, source_id))
await wait_until_waiting_on_lock(session, reviewer_pid)

result = await publish(publisher, change, cause=ReleaseCause.INGESTION)
assert result.release is not None
await waiting
```

Both directions passed in three consecutive runs.

## What gets stored

A payload is stored only for a source approved with `allows_storage`. A pending source
can still be recorded by checksum alone, and a rejected source accepts nothing. Payloads
are canonical JSON (sorted keys, compact separators, UTF-8, no NaN), capped at 256 KiB,
so the same object always has the same checksum whatever the key order the source sent.

One detail cost a test run: SQLAlchemy's `JSONB` stores Python `None` as the JSON value
`null`, not SQL NULL. With a CHECK requiring an object, every checksum-only insert failed.
`JSONB(none_as_null=True)` fixes it.

## Alternatives

- **Copy the licence onto every row.** A rejection would then be a mass update of
  immutable tables. The licence belongs to the source.
- **Check only at ingestion.** A review can reject a source between ingestion and
  publication. The gate sits where data becomes public, under a lock.
- **A foreign key per mapping target.** Seven nullable columns and an "exactly one"
  CHECK. For now the service checks that the target exists through the other modules'
  public facades, and the provenance models stay a leaf module.

## Trade-offs and open questions

- Rejecting a source blocks new data but keeps published revisions. How published data is
  taken down, if a licence ever requires it, is decided at the Stage 03 licence gate.
- Manual and correction releases may publish without a record; they are attributed by
  `created_by` and a note.
- The same task made an award over a played match correction-only; whether a change from
  awarded back to finished should be correction-only too is still open.

## Next steps

Task 02.4b adds point adjustments and the outbox for publication events. Stage 03 then
builds the first adapters on top of this gate, starting with a synthetic source.
