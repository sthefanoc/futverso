# ADR-023: Reconciliation and quarantine

- Status: Accepted; the four decisions marked below were approved by the owner on 2026-12-24
- Date: 2026-12-24

## Context

03.1 ([ADR-022](ADR-022-ingestion-contract-runs-and-staging.md)) stages normalised records
and publishes nothing. Before 03.4 can publish them, each staged record needs a verdict:
which canonical season, stage, round, clubs, venue and match it refers to, and whether the
change it carries can be published at all. The rules from Stage 03's plan are strict: no
fuzzy matching, a reference resolves only through a reviewed external mapping, and a
discrepancy blocks that record's publication instead of overwriting anything.

## Decision

- **Resolution only through confirmed mappings.** `provenance.public.active_mappings`
  returns proposed and confirmed rows; only `confirmed` resolves. A proposed mapping is
  reported as `mapping: proposed`, a missing one as `missing`. Nothing is matched by name.
- **Mapping keys.** Clubs, venues and matches use the source's raw reference. Seasons,
  stages and rounds are scoped, because `r01` exists in every season:
  `competition/season`, `competition/season/stage`, `competition/season/stage/round`, with
  `%` escaped as `%25` and `/` as `%2F`. A key longer than 200 characters is an
  `invalid_key` problem. *(Approved by the owner, 2026-12-24.)*
- **A missing `stage_ref` quarantines the record** (`mapping: missing_ref`): a match
  without a stage cannot be placed. *(Approved by the owner, 2026-12-24.)*
- **A pure rules module.** `ingestion/reconciliation.py` has no database access. The
  service prefetches one page's mappings, stages, rounds, participations, members, match
  snapshots and per-stage match indexes into a `Context`; `evaluate` returns a verdict
  deterministically. The match rules come from `matches.public.check_observation`
  (kickoff, leg, score and status transition, never as a correction).
- **Six verdicts**, one row per staged record in `staging_reconciliation`
  (migration `1410782612b5`):

  | Outcome | When | Stored |
  |---|---|---|
  | `new` | references resolve, the match is unmapped and its slot and natural key are free | `planned_slot`, `stage_id`, `state_checksum` |
  | `changed` | the mapped match's merged state differs and passes the rules | `match_id`, `expected_version`, `state_checksum` |
  | `unchanged` | the merged state has the published checksum | as `changed` |
  | `conflict` | a rule, identity or catalog check fails | `match_id` when known |
  | `unresolved` | a reference is missing, proposed or invalid | — |
  | `held` | an open error `CONFLICTING_DUPLICATE` concerns the record | — |

  `planned_slot` is `ing-` plus the first 24 hex digits of
  `sha256("{source_id}:{external_id}")`, so 03.4 creates the match idempotently. An
  existing unmapped match with the same slot or natural key (stage, home, away, leg) is a
  `MATCH_NOT_MAPPED` conflict: it is never attached silently.
- **Staging states.** `quarantined` (verdict `conflict`, `unresolved` or `held`) and
  `reconciled` (`new`, `changed`, `unchanged`). The guard keeps `blocked` final and never
  returns a record to `staged`; a later reconciliation moves records between the two.
- **Issues.** Seven reconcile codes: `UNRESOLVED_REFERENCES`, `REFERENCE_INCONSISTENT`,
  `MATCH_IDENTITY_MISMATCH`, `MATCH_NOT_MAPPED`, `STATUS_CONFLICT`, `MATCH_RULE_VIOLATION`
  and `STAGED_PAYLOAD_INVALID`. Details carry identifiers and rule names only. A partial
  unique index allows one open issue per (record, code), except `CONFLICTING_DUPLICATE`.
  Reconciliation resolves its own issues once they no longer apply, and resolves the open
  issues of an older record of the same external id as superseded. An issue a reviewer
  `ignored` with the same details is not reopened. Sync issues are never auto-resolved.
- **Operator resolution.** `reconcile.resolve_issue` sets `resolved` or `ignored` with a
  required note; resolving an open duplicate issue releases a held record.
- **Shared scope lock.** `reconcile` holds the same `(source, scope)` advisory lock as
  `sync`: one of them at a time per scope, failing fast with `RUN_IN_PROGRESS`. Records of
  a still-running or failed run wait (`pending_run`).
- **Sync idempotency after reconciliation.** A record whose latest checksum is unchanged
  is still unchanged in `quarantined` or `reconciled`; only `blocked` restages it.
- **Split of 03.3.** 03.3a (this ADR) is the engine. The admin CLI (`ingest sync`,
  `report`, `reconcile`, `resolve`), the `map-*` mapping commands including `map-match`,
  and the CLI traceback debt move to 03.3b. *(The split and `map-match` in 03.3b were
  approved by the owner, 2026-12-24.)*

## Alternatives considered

- **Fuzzy matching on names.** Rejected by the plan: a wrong merge corrupts history.
- **Unscoped round keys.** Rejected: `r01` repeats every season and stage.
- **One open issue per (record, code, details hash).** Rejected for the simpler
  (record, code) key: a record has one current problem of each kind, and a changed detail
  resolves the old issue and opens a new one.
- **Attaching an unmapped existing match by natural key.** Rejected: that is a merge
  without review; 03.3b's `map-match` makes it explicit.

## Consequences

- 03.4 publishes `new`, `changed` (with `expected_version`) and nothing else, and maps the
  matches it creates (owner decision 2, Stage 03).
- *Amended by 03.4a ([ADR-024](ADR-024-publication-of-ingested-records.md)):* a planned
  slot held by a match with the record's identity and state checksum (one an interrupted
  approval created) keeps the verdict `new`; any other owner is a `slot_taken` conflict
  that names the match. Reconciliation skips `published` records.
- An unlinked duplicate issue holds every record of that external id in the source until a
  reviewer resolves it.
- Issue volume grows with a backfill (one per quarantined record); reporting groups them
  by code and unmapped key (`ingestion.queries`).
- The downgrade returns `quarantined` and `reconciled` records to `staged` and drops the
  verdicts; nothing else is lost.

## Operating it from the admin CLI (task 03.3b)

- `ingest sync FILE --source SLUG --season-ref REF --actor HANDLE` stages the feed and,
  when the run succeeds, reconciles the scope; it prints both reports. A provider failure
  exits 1 with `SOURCE_ERROR`, the provider's code and the failed run (`run_id`,
  `has_cursor`), so `--resume-run-id` can continue it. A run stopped by `--max-pages` is
  printed without a reconciliation.
- `ingest reconcile` re-runs the reconciliation, typically after `map-*` confirmed the
  keys that `ingest report` lists under `unmapped_keys`.
- `ingest report` is read-only: the latest run, counts by state and verdict, open issues
  by code, the unmapped keys with the records each blocks, and up to 500 open issues
  (`--limit`, `--code`).
- `ingest resolve-issue ID --resolution resolved|ignored --note TEXT` calls
  `resolve_issue`; the note is stored, never printed.
- The disclosure rule holds: output carries identifiers (external ids, mapping keys,
  codes, field names), never source values, file paths or notes.
