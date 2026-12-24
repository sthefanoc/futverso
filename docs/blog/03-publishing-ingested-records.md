---
title: "Publish all of it or none of it: approving ingested football records"
slug: publishing-ingested-records
date: 2026-12-24
tags: [python, postgresql, sqlalchemy, ingestion, idempotency]
summary: "How Futverso turns reconciled match records into one dataset release, refuses a plan that went stale, and finishes an interrupted approval without a journal, using fictional data only."
status: draft
---

# Publish all of it or none of it: approving ingested football records

## Context

Reconciliation gave every staged match record a verdict: `new`, `changed`, `unchanged`,
or a reason to wait in quarantine. Nothing had been written to the matches yet. This step
publishes the `new` and `changed` verdicts of a season, from a fictional feed, through the
same write path every other change uses: one dataset release with immutable revisions.

## The problem

Three things make publication harder than "write what reconciliation planned".

1. **The plan can be stale.** Between reconciliation and approval, someone may confirm a
   mapping, edit a match or sync a newer file. Publishing the old plan would overwrite or
   duplicate what changed.
2. **One release, three writes.** The release (matches and revisions) belongs to the
   matches module, which owns its transaction. The match mappings belong to provenance.
   The record states belong to ingestion. They cannot share one transaction without
   crossing module boundaries.
3. **A crash between those writes** must leave something a second run can finish, not a
   half-published season.

## Alternatives

- **Publish the stored verdicts as they are.** Simple, and wrong as soon as the data
  moves. Rejected.
- **Publish the fresh part of a stale batch.** The operator previewed one plan and would
  get another. Rejected: all of it or none of it.
- **A journal table of approval steps.** It works, but it is one more state machine to
  keep right. Rejected: the data already carries the keys to resume.

## Implementation

`ingest approve --source SLUG --season-ref REF --actor HANDLE` takes the same scope lock
as sync and reconciliation, then derives every verdict again with the reconciliation's
own rules. If any verdict that would publish differs from the stored one, it reconciles
the scope and stops with `PLAN_STALE`. Nothing is published.

The plan has a checksum: SHA-256 over the sorted
`[external_id, outcome, match_id, planned_slot, expected_version, state_checksum]` rows. A
`--dry-run` prints it (the admin CLI rolls the whole run back), and
`--expect-plan CHECKSUM` publishes only that exact plan.

Then three commits:

1. One `ingestion` release through `publish_release`, each change naming its source record.
   A concurrent edit surfaces there as a version or slot conflict, and becomes
   `PLAN_STALE`.
2. A confirmed match mapping for each match the release created, with the approving actor
   as proposer and reviewer.
3. Each record moves to `published` with the dataset version of its revision.

Recovery needs no journal because every step is findable. A created match sits in a
deterministic slot, `ing-` plus a hash of the source and external id. On the next run,
reconciliation sees that slot holding a match with the record's identity and checksum and
keeps the verdict `new`. `publish_release` treats the identical match as a no-op. The
published version is read back from the revision's source record. Only ingestion releases
may use `ing-` slots, so a manual edit cannot occupy one.

## Tests

- 30 fictional matches: one release, 30 matches and revisions linked to their source
  records, one outbox event, 30 confirmed match mappings, 30 published records. A second
  approval writes nothing.
- An update feed: one release with three revisions, and the rescheduled match keeps its id.
- Interruptions after the release and after the mappings, injected by replacing one
  function for one call: the next approval ends with the same counts and versions.
- A stale plan, a wrong `--expect-plan` and an editor's release mid-approval all end with
  `PLAN_STALE` and no new release.
- A dry run leaves every table's row count unchanged and writes no outbox event.

## Trade-offs

- **A generated 24-club season (552 records)** publishes in about 3.7 s locally. Almost all
  of it (3.3 s) is `publish_release` writing 552 new matches one by one, which is fine for a
  season-sized batch.
- **Refusing the whole batch** means one moved match delays a season. The refusal
  reconciles the scope, so the operator can preview again and approve at once.
- **Auto-confirmed match mappings** are identity creation, not a merge: the match did not
  exist before the release. Clubs, venues, rounds and seasons still need a reviewed mapping.

## Next steps

Expose each match's source references on the API, publish the demo season through
`ingest approve`, and add the approval steps to the local smoke test.
