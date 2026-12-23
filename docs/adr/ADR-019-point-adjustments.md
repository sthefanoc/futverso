# ADR-019: Point adjustments as an immutable lineage in dataset releases

- Status: Accepted; scope (stage) and bounds (±99) approved by the owner on 2026-12-23
- Date: 2026-12-23

## Context

Standings (Stage 04) are points from results plus points that a competition body adds or
removes: a deduction for an administrative breach, points restored on appeal, an award
written into a ruling. [04-standings.md](../04-standings.md) requires that a table can be
rebuilt as of any dataset version, so these adjustments need the same guarantees as
results ([ADR-008](ADR-008-immutable-match-revisions-and-dataset-releases.md)): nothing
published is overwritten, and version N reads the same forever.

Adjustments also change: an appeal halves a deduction, or overturns it. A mutable
`points` column would make earlier versions impossible to reproduce.

## Decision

- **Table and module.** `point_adjustment` lives in `modules/matches`, next to
  `dataset_release`. It is published by `publish_release` under the same advisory lock,
  in the same release as any match revisions of the call. A separate standings module
  writing into the matches module's release table would break the module boundaries.
- **Scope.** **Owner decision (approved 2026-12-23).** An adjustment belongs to one stage
  member: the composite FK `(stage_id, participation_id) → stage_membership`. A
  season-wide penalty is recorded on the stage the regulation applies it to. Points are
  an integer from −99 to 99, never 0.
- **Lineage, not updates.** Rows are immutable (trigger, `matches_row_immutable()`):
  - a root row is an `apply` with its points;
  - an amendment is a new `apply` row that supersedes one earlier `apply` row;
  - a revocation is a `revoke` row (no points) that supersedes one earlier `apply` row.

  `supersedes_id` is unique, so the lineage is linear and a row is superseded at most
  once. A composite FK keeps it inside the same stage member. A BEFORE INSERT trigger
  requires the superseded row to be an `apply` row published in an earlier release, so
  a row never supersedes something in its own release or a revocation.
- **As-of read.** The adjustments in effect at version V are the `apply` rows published
  at or before V that nothing published at or before V supersedes:
  `matches.public.stage_adjustments_as_of(session, stage_id, V)`, ordered by
  `(effective_on, id)`.
- **Effective date.** `effective_on` is a date (a ruling has a date, not an instant), and
  `effective_round_id` optionally names the round from which it applies, for the
  per-round tables of Stage 04. `decision_uri` may point at the ruling (`https://`).
- **Idempotent import.** An optional `slot` (slug, root rows only, unique per stage) keys
  a decision: re-publishing an identical root in the same slot is a no-op; a different
  one is a `SLOT_CONFLICT`.
- **Errors.** Superseding a row that is already superseded is `VERSION_CONFLICT` (409),
  also under concurrency: publications serialize on the lock, and the unique index is the
  backstop. Superseding a revocation, zero or out-of-range points and every
  `ck_point_adjustment_*` violation are `INVALID_ADJUSTMENT` (422). A participant outside
  the stage is `NOT_STAGE_MEMBER`; an unknown stage, round or superseded row is
  `UNKNOWN_REFERENCE`.
- **Provenance.** An adjustment may name its `source_record_id`; it goes through the
  licence gate of [ADR-018](ADR-018-source-provenance-and-licence-gate.md), and an
  `ingestion` release requires it.
- **Lock order** inside `publish_release`: the publication lock, the matches
  `FOR UPDATE`, the sources `FOR SHARE`, then the superseded adjustments `FOR UPDATE`,
  each in id order.

## Consequences

- Every version's adjustments are reproducible; a test captures six versions and reads
  each again after the last release.
- Standings compute "points from results + adjustments in effect"; neither is stored as
  a total.
- The publication lock now also covers adjustments (debt row in
  `development-progress.md`).
- Not modelled: adjustments to a whole season or competition, non-point sanctions
  (deducted goals, forfeits without a score), and who may publish them (the write path is
  internal; the admin CLI arrives in 02.5).
