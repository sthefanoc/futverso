---
title: "Staging before publishing: a provider contract and resumable, idempotent ingestion runs"
slug: ingestion-contract-and-staging
date: 2026-12-24
tags: [python, pydantic, postgresql, sqlalchemy, ingestion, idempotency]
summary: "How Futverso's first ingestion step turns any source into the same DTOs, stages them with a checksum so an identical reimport writes nothing, and resumes a failed run from the last committed page, using fictional CSV files only."
status: draft
---

# Staging before publishing: a provider contract and resumable, idempotent ingestion runs

## Context

Futverso's Stage 02 built the place where match data ends up: immutable match revisions in
numbered dataset releases, raw observations with their checksums, and a licence gate that
refuses to publish anything a source's licence does not allow. Stage 03 has to fill it.
The plan is the usual pipeline (fetch, validate, normalise, reconcile, publish), with two
hard requirements: reprocessing must be idempotent, and a long backfill must resume after
a failure instead of starting over.

There is one more constraint, and it shaped the whole task. No real data source has been
approved yet. The owner decided that Stage 03 starts with synthetic adapters only, and that
the licence decision (which sources, their terms, the takedown procedure) comes before the
first real import. So this step reads fictional CSV files, and nothing is published yet.
Publication comes later in the stage.

## The problem

A provider is anything that can answer "give me the matches of this season, a page at a
time". Each source has its own status codes, kickoff formats and ways to be wrong. We want
three things from the first step of the pipeline:

1. One shape for every source, validated strictly enough that a bad row is caught here and
   not when it is published.
2. An answer to "has this record changed since the last import?" that does not depend on
   the source telling us.
3. Runs that can fail halfway (a source goes down, the process is killed) and resume
   without skipping or duplicating anything.

## Alternatives

- **Normalise straight into match revisions.** That is what publication does, but it needs
  every external id resolved to one of our own ids first. Unresolved ids would block the
  whole page. A staging table lets us keep what we fetched and resolve it later (03.3).
- **Deduplicate on the raw observation only.** Provenance already stores each raw payload
  once per checksum. But "this raw row exists" is not the same as "this record is
  unchanged": a source that goes from A to B and back to A sends a payload we have seen,
  yet the record did change. We compare against the *latest* staged state instead.
- **One transaction per page.** It would be the simplest to reason about, but provenance
  services commit their own transactions (a convention of every module), and breaking it
  for one caller widens a facade other modules depend on. We use two commits per page and
  show below why the gap between them is harmless.

## Implementation

### The contract

The protocol is small and async, like the service that drives it:

```python
class FootballProvider(Protocol):
    @property
    def source_slug(self) -> str: ...

    def capabilities(self) -> Coverage: ...

    async def list_competitions(self) -> list[ProviderCompetitionDTO]: ...

    async def list_seasons(self, competition_ref: str) -> list[ProviderSeasonDTO]: ...

    async def fetch_matches(
        self, season_ref: str, cursor: str | None, updated_since: datetime | None
    ) -> Page[StagedItem]: ...
```

`ProviderMatchDTO` speaks the domain's vocabulary (`MatchStatus`, `TimePrecision`), so an
adapter's job is translation. The DTO's validators repeat the database CHECKs of
`match_revision`: no club plays itself, an `exact` kickoff has both a time and a local
date, a scheduled match has no score, a finished match does. A row that fails becomes a
`RejectedRow` with field locations and error types only (`loc="status",
type="unknown_status"`), never the input value. A test reads every issue the service
wrote for the invalid fixture and checks that none of its raw cells appears.

### A cursor that knows which file it belongs to

The synthetic CSV adapter pages through the file by row offset. Its cursor also carries
the first 16 hex characters of the file's SHA-256:

```
v1:3b7e13a39407e8dd:200
```

If the file changes between a failed run and its resume, the digest no longer matches and
the adapter raises `INVALID_CURSOR`. Without this, the resume would carry on from row 200
of a different file and skip or repeat rows. The test changes one character in the file and
watches the resume fail.

Kickoffs in the file carry their UTC offset (`2033-04-02T16:00:00-03:00`). The adapter
takes the local date from the offset, so no time-zone database is involved. A row with a
date and no time becomes `date_only`. A row with neither becomes `unknown`. We never invent
midnight.

### Unchanged means "the same as the latest staged state"

For every record the service computes the checksum of the normalised DTO and compares it
with the latest staged record of the same source and external id:

```python
select(StagingRecord)
    .ext(distinct_on(StagingRecord.external_id))
    .where(
        StagingRecord.source_id == source_id,
        StagingRecord.record_type == RecordType.MATCH,
        StagingRecord.external_id.in_(set(external_ids)),
    )
    .order_by(StagingRecord.external_id, StagingRecord.staged_seq.desc())
```

`staged_seq` is an identity column. UUIDv4 ids are not ordered, and two rows of one
transaction share their `created_at`, so neither could tell which record is the latest.
The plan uses `ix_staging_record_latest (source_id, record_type, external_id, staged_seq
DESC)`.

An equal checksum is counted as unchanged and nothing is written. Going from A to B and
back to A restages A, because B is now the latest. The raw payload of A is not stored
again: provenance finds it by its checksum.

### Two commits per page, and why the gap is harmless

Each page is two transactions:

1. the raw rows become `source_record` observations through
   `provenance.service.record_observations`, which commits;
2. the staged records, the issues, the run's counters and the new cursor commit together.

The cursor moves only in the second commit. If the process dies between the two, the raw
observations stay without staged records, and the cursor still points at the start of the
page. The retry records the same observations again. They are idempotent by checksum, so
it finds the existing rows, stages them and moves on.

### One run per source and season

A run takes `pg_try_advisory_lock` for its source and scope, on a connection of its own.
The run's session commits page by page, and after each commit SQLAlchemy may hand it a
different pooled connection, so the lock cannot live there. A second run fails at once
with `RUN_IN_PROGRESS` instead of waiting. If a process is killed, its run row still says
`running` but its lock is gone. The next run takes the lock, marks the stale row `failed`
with `INTERRUPTED`, and an operator can resume it.

A guard trigger keeps the run honest. Its counters only grow, `records_seen` must equal
`staged + unchanged + rejected`, and its status only moves `running → succeeded | failed`
or `failed → running` (a resume).

## Tests

All tests use fictional data: clubs `ext-club-01` to `ext-club-06`, the source
`futverso-synthetic-feed` on `https://feed.futverso.example/`. Measured locally on
PostgreSQL 16 (CI runs 17):

| Scenario | Result |
|---|---|
| First import of the 30-match file | 30 seen, 30 staged, 30 raw records; about 0.13 s |
| Identical reimport (5 pages of 7) | 30 unchanged; zero new staged or raw rows |
| Update file (one rescheduled, two results) | 3 staged, 27 unchanged |
| Back to the first file | 3 restaged, 27 unchanged, zero new raw rows |
| Provider down on page 2 of 5, then resume | same staged set (external id and checksum) as a one-shot run |
| A generated 552-row season (24 clubs) | 1.6 s fresh, 0.75 s for an identical reimport |

The resume test is the one that matters most:

```python
failing = FailingProvider(csv_provider(page_size=6), 2, ProviderUnavailableError("down"))
with pytest.raises(IngestionSourceError) as caught:
    await sync(session, source_id, failing)
assert caught.value.provider_code == "SOURCE_UNAVAILABLE"
failed = await session.scalar(select(IngestionRun))
assert failed.cursor.endswith(":6")  # the end of page 1

resumed = await sync(session, source_id, csv_provider(page_size=6), resume_run_id=failed.id)
assert await _staged(session) == expected  # the set a one-shot run staged
```

There are also these tests:
- the refusals (unknown, pending and non-synthetic sources, a provider of another source),
  which write zero rows in all four tables;
- a source rejected between two pages, which stops the run and keeps the first page;
- the guard triggers and keys, through raw SQL;
- the concurrency test. The first run is paused inside its provider by an `asyncio.Event`
  while it holds the lock. A second run of the same season fails at once, and a run of
  another season succeeds in parallel.

## Trade-offs

- **The staging table copies licensed data.** `normalized_payload` is a copy of what the
  source sent, and the payload purge of the licence gate does not cover it yet. That purge
  must exist before the first real source. It is on the licence-gate checklist.
- **One extra connection per running run**, for the lock.
- **The adapter ignores `updated_since`.** Every sync is a full resync of the season, and
  the checksum comparison keeps that cheap. Real providers with incremental feeds will
  use it.
- **No ingestion is enabled for real sources.** Only approved synthetic sources pass the
  run service's guard. Lifting it needs the owner's licence decision and an amendment to
  ADR-022.

## Next steps

Next, staged records are reconciled. External ids are resolved through confirmed external
mappings, never by fuzzy name matching, and unresolved ones go to quarantine. After that,
reconciled records are published as dataset releases, with a source reference on every
published match. The `awarded → finished` transition also becomes correction-only before
the first automated publisher runs.
