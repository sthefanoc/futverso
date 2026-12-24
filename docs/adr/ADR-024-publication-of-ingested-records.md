# ADR-024: Publication of ingested records

- Status: Accepted; the decisions marked *pending* use the plan's defaults and wait for the
  owner's confirmation before merge
- Date: 2026-12-24

## Context

03.3 ([ADR-023](ADR-023-reconciliation-and-quarantine.md)) leaves each staged record with a
verdict. A `new` or `changed` verdict is a planned change to a match; nothing writes it.
Publication must go through the single write path of
[ADR-008](ADR-008-immutable-match-revisions-and-dataset-releases.md)
(`matches.service.publish_release`), keep the licence gate of
[ADR-018](ADR-018-source-provenance-and-licence-gate.md), and never publish a plan that no
longer matches the data. A crash between steps must not leave a state that a second run
cannot finish.

## Decision

- **`ingestion.publish.approve`**, run by `ingest approve --source SLUG --season-ref REF
  --actor HANDLE [--run-id ID] [--expect-plan CHECKSUM] [--dry-run]`. It holds the same
  `(source, scope)` advisory lock as sync and reconciliation, and refuses unknown and
  non-synthetic sources (the Stage 03 licence gate).
- **Batch.** The latest record of each external id in the scope whose run succeeded and
  whose state is `reconciled`; `--run-id` narrows it to one run (a run of another source or
  scope is `RUN_NOT_IN_SCOPE`). Blocked, published, quarantined, pending-run and other-run
  records are counted under `skipped` and left alone.
- **Re-derivation.** Approval derives every verdict again with the same prefetch and
  `evaluate` as reconciliation. The batch is stale when a verdict that would publish (now
  or when it was stored) differs from the stored one, or two records target one match.
  A stored `new`/`changed` that now derives `unchanged` is not stale: an interrupted
  approval published it.
- **`PLAN_STALE` refuses the whole batch.** On a stale batch, a mismatching
  `--expect-plan`, or a `MatchVersionConflictError`/`SlotConflictError` from a concurrent
  writer, approval reconciles the scope again (when the data moved) and publishes nothing.
  *(Pending owner confirmation.)*
- **Plan checksum.** SHA-256 of the canonical JSON of the sorted
  `[external_id, outcome, match_id, planned_slot, expected_version, state_checksum]` rows.
  A dry run prints it; `--expect-plan` pins the publication to exactly that plan.
- **Three commits, each all or nothing.**
  1. One `ingestion` release: a `NewMatch` per `new` (slot `planned_slot`, observed at the
     source record's `acquired_at`) and a `MatchUpdate` per `changed` (with
     `expected_version`), each naming its `source_record_id`; one `data.changed` event.
  2. `provenance.service.confirm_ingested_match_mappings`: a confirmed `match` mapping per
     created match, with the approving `--actor` as proposer and reviewer and the note
     "Created by ingestion approval." A proposed mapping to the same match is confirmed; a
     mapping to another match is `MAPPING_CONFLICT`. *(Auto-confirmation by the actor is
     pending owner confirmation.)*
  3. Each record whose match has a revision observed in it becomes `published`, with
     `published_version` set to that revision's dataset version.
- **Recovery without a journal.** After a crash between commits, the next approval finds
  the created matches by their deterministic slot: `evaluate` keeps a record `new` when
  its planned slot holds a match with the same identity (home, away, round, leg) and the
  same state checksum, `publish_release` treats the identical `NewMatch` as a no-op, and
  commit 3 reads the version from the revision's `source_record_id`.
- **`ing-` slots are reserved.** `publish_release` refuses a `NewMatch` with an `ing-`
  slot unless the release cause is `ingestion`.
- **States.** Migration `31242df169d0` adds `published` and `published_version` (FK
  `dataset_release`, RESTRICT) with `ck_staging_record_published_iff_version`. The guard
  allows `reconciled → published` once, with its version; `published` is final.
  Reconciliation skips published records (`skipped_published`).
- **Structure report.** After publishing, approval reports `catalog.public.
  check_season_structure` for each season the batch touches; issues are reported, never
  blocking.
- **Split of 03.4.** 03.4a (this ADR) is the service, the command and the state. The
  `source_refs` read model, the OpenAPI and client change, the 2033 demo season and the
  compose smoke move to 03.4b. *(Pending owner confirmation.)*

## Alternatives considered

- **Publishing the stored verdicts as they are.** Rejected: a mapping, a match or a feed
  may have moved since reconciliation; re-deriving costs one prefetch.
- **Publishing the fresh part of a stale batch.** Rejected: what a dry run previewed is
  what gets published, or nothing is.
- **A publication journal table.** Rejected: slots and `source_record_id` already make
  every step idempotent.
- **One transaction for the release, mappings and states.** Rejected: `publish_release`
  owns its transaction (ADR-008); widening it would cross three modules' writes.

## Consequences

- Ingestion imports `matches.service` in `publish.py` only (boundary test).
- `publish_release` dominates the time of a large first approval: a generated 552-row
  season publishes in about 3.7 s locally, 3.3 s of it inside `publish_release`.
- The downgrade returns `published` records to `reconciled` and drops
  `published_version`; releases, matches and mappings stay.
