# ADR-018: Source provenance and the licence gate

- Status: Accepted; the five owner decisions below were approved by the owner on
  2026-12-23
- Date: 2026-12-23

## Amended by 03.8a

[ADR-030](ADR-030-takedown-staged-purge-and-source-cli.md): the purge extends to staged copies (`staging_record.normalized_payload`, a one-way
purge that keeps the checksum), and an append-only `source_takedown` withholds a source's
results (whole source or one season) from public reads without deleting any revision.

## Context

[00-architecture.md §6](../00-architecture.md) requires a source catalogue with the
licence URL, the allowed uses (store, display, redistribute, derive, ML, fantasy),
attribution, the terms review, retention and an `approved`/`pending`/`rejected` decision,
and it requires that incompatible imports and publications are blocked. Every material
change must record its `source_record`. Stage 03 adds real ingestion, but no real source
is licensed yet ([03-ingestion.md](../03-ingestion.md)): the gate has to exist, and be
tested with synthetic data, before any real data arrives.

ADR-006 already says canonical ids are Futverso's own and sources are adapters, and
ADR-008 says published revisions are never overwritten.

## Decision

- **Module.** A new `modules/provenance` with three tables:
  - `source`: a data source and its licence review;
  - `source_record`: one raw observation, deduplicated by
    `(source, record_type, external_id, checksum)`;
  - `external_mapping`: a reviewed `(source, entity type, external id) → canonical id`.
- **Licence states.** **Owner decision (approved 2026-12-23).** `pending`, `approved` and
  `rejected`. A new source is `pending` with every use off. A CHECK allows a use only on
  an `approved` source, and approval needs a `terms_url` and a review date and reviewer.
  Synthetic sources (fictional data, `.example` URLs only, also a CHECK) may be approved
  at registration: there is no third-party licence to review.
- **What may be stored.** A raw payload is stored only when the source is approved with
  `allows_storage`. Otherwise only a checksum is accepted, so Futverso can still record
  that it saw a record without keeping it. A rejected source accepts nothing. Payloads
  are canonical JSON (sorted keys, compact, UTF-8), at most 256 KiB, hashed with SHA-256.
- **The publish gate.** `publish_release` (ADR-008) takes an optional
  `source_record_id` on every change, and `cause=ingestion` requires one. After the
  publication lock and the match locks, it loads the records joined to their sources
  `FOR SHARE OF source`, in source id order. An unknown record raises
  `UNKNOWN_REFERENCE` (422); a source not approved for both storage and display raises
  `SOURCE_USAGE_NOT_PERMITTED` (409); the whole release is refused. A no-op change
  writes nothing, so it links no record. `match_revision.source_record_id` is not part
  of the revision checksum: the same state from another record is still a no-op.
- **Reviews and publications serialize.** `review_source_terms` locks the source
  `FOR UPDATE`. A review waits for publications and observations in flight, and those
  started during a review wait for it and then see its result (PostgreSQL re-reads a
  locked row after the wait). Lock order everywhere: publication advisory lock →
  matches by id → sources by id, so there is no deadlock.
- **Rejection.** **Owner decision (approved 2026-12-23).** Rejecting a source blocks new
  records, mappings and publications. Purging payloads stays allowed (it is how a
  rejection is honoured). Published revisions and their checksums stay: they are the
  history standings were computed from. How published data is taken down, if a licence
  requires it, is decided at the Stage 03 licence gate.
- **Purge.** `purge_payloads` sets `payload` to NULL and stamps `payload_purged_at` for
  the records of a source acquired before a cutoff. The checksum stays.
- **Guards in PostgreSQL** (SQLSTATE 23000, like ADR-007 and ADR-008):
  - `source`: never deleted; `slug`, `kind` and `is_synthetic` never change;
  - `source_record`: never deleted; the only update is the purge, once;
  - `external_mapping`: never deleted; identity never changes; status only moves
    `proposed → confirmed | rejected` or `confirmed → retired`.
- **Mappings.** A partial unique index allows one `proposed` or `confirmed` mapping per
  key; rejected and retired rows stay as history. `canonical_id` has no foreign key (it
  points at one of seven tables); the service checks it exists through
  `catalog.public.existing_ids` and `matches.public.existing_match_ids`. Only confirmed
  mappings resolve.
- **Expand-only columns.** `club_alias.source_id` (nullable, FK `source`) and
  `match_revision.source_record_id` (nullable, FK `source_record`, partial index on the
  linked rows). Both are additive: no existing row changes.
- **Boundaries.** **Owner decision (approved 2026-12-23).** `provenance.models` is a leaf
  (it imports only `core.db`). The catalog and matches models import it only to register
  the referenced tables; `matches.service` reads it only through `provenance.public`; the
  provenance service reads the other modules only through their `public` facades.
  `core` never imports a module. AST tests enforce all of this.
- **Recorded for 02.4b (not implemented here).** **Owner decision (approved 2026-12-23).**
  Point adjustments are stage-scoped, within ±99 points.
- **Awarded over finished.** **Owner decision (approved 2026-12-23).** Only
  `finished → awarded` becomes correction-only (`TRANSITIONS[finished] = {finished}`),
  following the owner's 2026-12-23 decision that an awarded result over a played match is
  a correction. Whether `awarded → finished` should also be correction-only is open.

## Alternatives considered

- **A licence flag on each row instead of a source table.** Rejected: the licence is a
  property of the source and changes over time; copying it into every row would make a
  rejection a mass update of immutable tables.
- **Checking the licence only at ingestion.** Rejected: a review can reject a source
  between ingestion and publication. The gate sits where data becomes public, under a
  lock, so the decision cannot race.
- **A foreign key per entity type on `external_mapping`.** Seven nullable columns and a
  "exactly one" CHECK. Rejected for now: the service check is enough while mappings are
  written only by reviewed tools, and it keeps the provenance module a leaf.
- **Deleting rejected data.** Rejected: ADR-008 never deletes published revisions; the
  takedown procedure is a Stage 03 licence-gate decision.

## Consequences

- No ingestion can publish without a record from an approved source, and Stage 03
  inherits that gate instead of re-implementing it.
- Manual and correction releases may still publish without a record; they carry a
  `created_by` and a `note` (ADR-008).
- A long review blocks publications that cite that source until it commits; reviews are
  single-row updates, so the wait is short.
- Mapping targets are checked by the service, not by PostgreSQL; a canonical row cannot
  be deleted anyway (RESTRICT and no delete services).
