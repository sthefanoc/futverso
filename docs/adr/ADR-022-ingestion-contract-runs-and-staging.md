# ADR-022: Ingestion contract, runs and staging

- Status: Accepted (amended by 03.7a, 03.7b and 03.8b)
- Date: 2026-12-24

## Amended by 03.8b

[ADR-031](ADR-031-openfootball-adapter.md) (03.8 decisions approved by the owner on
2026-12-25) lifts the synthetic-only guard for approved real sources. Every provider
declares `synthetic`, and `ensure_ingestible(session, source_id, *, provider)` refuses a
provider of another source or of the other kind (`PROVIDER_SOURCE_MISMATCH`) and a real
source with no `REAL_SOURCES` entry (`SOURCE_NOT_ENABLED`), then checks the licence as
before. The CSV and fictional providers keep refusing real sources. `publish._check_source`
keeps the registry rule only. A real source's scope is fetched at most once a day
(`FETCH_TOO_SOON`).

## Amended by 03.7a and 03.7b

[ADR-028](ADR-028-http-provider-harness-and-backfill.md) (approved by the owner on
2026-12-25): beside the synthetic-only guard, an HTTP provider may only reach the hosts
of `INGEST_HTTP_ALLOWED_HOSTS`, and before the licence gate (G1) every one of them must be
an RFC 2606 `.example` name, checked when the settings load. `ProviderError` gains an
optional `retry_after_s`, carried by `IngestionSourceError`. The source check becomes the
public `ensure_ingestible(session, source_id, *, provider_slug)` in 03.7b (same checks, codes
and order), which `sync` and the backfill call before any provider request.

## Context

Stage 03 ([03-ingestion.md](../03-ingestion.md)) asks for a vendor-independent pipeline:
fetch, validate, normalise, reconcile, publish, with idempotent reprocessing and resumable
backfills. Stage 02 already holds the target of that pipeline: immutable match revisions
in numbered releases (ADR-008), the provenance tables and the licence gate (ADR-018) and
the outbox (ADR-020). The spec also says not to block development on data contracts and
to use synthetic fixtures. Owner decision (2026-12-23): Stage 03 starts with synthetic
adapters only, and the licence gate (which real sources, the terms review of each, the
takedown procedure) is decided before the first real import.

The whole pipeline is about twice the size of a reviewable change, so it is split at its
natural seam: task 03.1 stops at staging; reconciliation (03.3) and publication (03.4)
follow.

## Decision

- **One provider protocol.** `FootballProvider` (`modules/ingestion/contract.py`) exposes
  `source_slug`, `capabilities()` (`Coverage`), `list_competitions`, `list_seasons` and
  `fetch_matches(season_ref, cursor, updated_since) -> Page[StagedItem]`. It is async,
  like the run service and the CLI. Lineups and statistics are not declared: they become
  separate optional protocols when a source supports them (no abstraction without a
  second implementation, architecture §3).
- **DTOs in the domain's vocabulary.** `ProviderMatchDTO` (Pydantic, frozen,
  `extra="forbid"`) uses `MatchStatus` and `TimePrecision` from `matches.models`; adapters
  translate source codes. Its validators mirror the `match_revision` CHECKs, so a bad row
  becomes an ingestion issue at staging time, not a failure at publication. Rejected rows
  carry field locations and error types only, never input values.
  Provider errors carry a fixed code and fixed text, never source data or file paths.
- **A synthetic CSV adapter.** `SyntheticCsvProvider` reads a local file of fictional
  matches (fixed header, UTF-8, at most 10 MiB and 50,000 rows). Kickoffs carry their UTC
  offset, so no time-zone database is needed and a kickoff without a time becomes
  `date_only` or `unknown`, never an invented midnight. The cursor is
  `v1:<first 16 hex of the file's SHA-256>:<row offset>`: a file that changed between a
  failure and its resume raises `INVALID_CURSOR` instead of skipping or repeating rows.
- **Three tables** (migration `5c0e3d7a91b4`):
  - `ingestion_run`: one run of one source over one scope (`season:<ref>`), with its
    counters (`records_seen = staged + unchanged + rejected`), its committed `cursor` and,
    when failed, an `error_code`. A guard trigger keeps the identity, lets the counters
    only grow and allows `running → succeeded | failed` and `failed → running` (resume).
  - `staging_record`: a normalised record with the checksum of its DTO, linked to its raw
    `source_record` through a composite key on `(source_record_id, source_id)`. Only its
    state changes (`staged → blocked`). `staged_seq` (an identity column) orders "latest".
  - `ingestion_issue`: a problem found by a run (`INVALID_RECORD`,
    `CONFLICTING_DUPLICATE`), never holding input values; resolved once (03.3).
- **Idempotency by the latest staged checksum.** For each record the service compares the
  DTO checksum with the latest staged record of the same `(source, type, external id)`
  (index `ix_staging_record_latest`). An equal checksum counts as unchanged and writes
  nothing; a blocked latest record is restaged. Comparing with the latest (not with any
  earlier record) catches A → B → A. Raw observations are deduplicated separately by
  provenance.
- **Two commits per page.** The raw rows go through `provenance.service.record_observations`
  (one transaction, idempotent by checksum); then the staged records, issues, counters and
  the cursor commit together. The cursor moves only after a fully staged page. A crash
  between the two commits leaves an orphan `source_record`, which is harmless: the retry
  finds it by its idempotency key.
- **One run per source and scope.** The run holds `pg_try_advisory_lock` on a dedicated
  connection (the run's session commits page by page and may change pooled connections);
  a second run fails at once with `RUN_IN_PROGRESS`. A partial unique index allows one
  `running` row per source and scope as a backstop. With the lock held, a `running` row is
  stale (its process died): it becomes `failed` with `INTERRUPTED` and can be resumed.
- **Synthetic sources only** (owner decision, 2026-12-23). `sync` refuses a non-synthetic
  source (`SOURCE_NOT_ENABLED`) and one not approved for storage before writing anything.
  Lifting the guard needs the owner's licence-gate decision and an amendment to this ADR.
- **Nothing is published here.** No `publish_release`, no Celery task, no HTTP endpoint and
  no CLI command in 03.1.

## Alternatives considered

- **One transaction per page through a flush-only provenance API.** Rejected: it breaks
  the "every service function commits" convention of the modules and widens the
  provenance facade; the orphan record of the two-commit design is harmless.
- **Dedup on `source_record` only.** Rejected: it cannot tell "unchanged" from "back to an
  earlier value" (A → B → A), and two raw forms of one normalised record would restage.
- **Ordering "latest" by UUID or `created_at`.** Rejected: UUIDv4 is unordered and two
  rows of one transaction share `created_at`; `staged_seq` is deterministic.
- **A blocking advisory lock.** Rejected: a second run would wait for the first instead of
  telling the operator one is in progress.

## Consequences

- 03.3 reconciles staged records through confirmed `external_mapping` rows and adds
  quarantine states (expand-only on the `validation_state` CHECK); 03.4 publishes them.
  See [ADR-023](ADR-023-reconciliation-and-quarantine.md) (03.3a) and
  [ADR-024](ADR-024-publication-of-ingested-records.md) (03.4a: the `published` state,
  final, with `published_version`).
- `staging_record.normalized_payload` is a copy of licensed data that ADR-018's purge does
  not cover: a staged-payload purge must exist before the first real source (licence gate).
- The run service is async; ADR-005 notes sync SQLAlchemy in workers. The Celery task
  (03.6) decides between `asyncio.run()` per task and a sync path (an ADR-005 amendment).
- Each running run holds one extra pooled connection for its lock.
