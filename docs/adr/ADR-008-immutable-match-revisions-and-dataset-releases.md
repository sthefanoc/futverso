# ADR-008: Immutable match revisions and dataset releases

- Status: Accepted
- Date: 2026-12-23

## Context

[00-architecture.md §2](../00-architecture.md) (ADR-008) states that published results are
never overwritten: a correction is a new version, and every derived number (standings,
simulations, fantasy points) must be reproducible "as published at" a point in time.
Results change for many reasons: a match is postponed and rescheduled, a score is
corrected, a match is abandoned and later awarded, a source re-sends the same data.

Task 02.3a needs a schema and a write path for matches that keep every observed state,
expose a cheap "current" view for the list endpoint (02.3b), and answer "what did the
stage look like at release N" for standings (Stage 04).

## Decision

- **Three tables.** All three live in the new `modules/matches` module:
  - `dataset_release` is one publication;
  - `match` is the immutable identity of a fixture plus the current projection;
  - `match_revision` holds every observed state, append-only.
- **Releases.**
  - Every write goes through one entry point, `publish_release`. Each call creates at most
    one release.
  - `dataset_release.version` is a gapless bigint, allocated as `max + 1` under a
    transaction-level advisory lock. Versions therefore commit in version order, and
    "as of version N" is a stable snapshot.
  - A release records its `cause` (`ingestion`, `correction`, `manual`, `seed`), who
    published it (`created_by`), an optional `note` and `published_at`.
- **Revisions.** Each revision stores:
  - `status` and the kickoff with its precision (`exact`, `date_only` or `unknown`);
  - the venue and the neutral flag;
  - the scores: regular time, extra-time goals only, and the penalty shoot-out (never
    counted as goals);
  - `counted`, `observed_at`, an optional `note`, and a SHA-256 `checksum` of the material
    fields.

  The per-row invariants are CHECKs. Examples:
  - scores are paired and non-negative;
  - no score before play;
  - a finished match has goals;
  - a finished shoot-out has a winner;
  - only results count.
- **Projection.**
  - `match` points at its latest revision (`current_revision_id`, `current_version`)
    and copies the status and kickoff. Generated `sort_on`/`sort_at` columns sort unknown
    dates last.
  - The pointer is a composite foreign key to `match_revision(id, match_id)`, deferred to
    COMMIT.
  - Deferred constraint triggers re-check at COMMIT that the pointer names the latest
    revision and that the copies equal it.
- **Immutability in the database.**
  - Triggers reject UPDATE and DELETE on `dataset_release` and `match_revision`.
  - They reject DELETE on `match`, any change to a match's identity, and any projection
    move that does not go forward.
  - TRUNCATE stays an administrative operation.
- **State machine.**
  - A fixed transition table governs the statuses (`scheduled`, `live`, `suspended`,
    `postponed`, `cancelled`, `finished`, `awarded`, `abandoned`).
  - A release with cause `correction` may leave the graph.
  - Only a correction may change the score of a finished or awarded match.
  - Moving between `finished` and `awarded`, in either direction, needs a correction:
    `TRANSITIONS[finished]` is `{finished}` (02.4a) and `TRANSITIONS[awarded]` is
    `{awarded}` (03.2, amendment of 2026-12-24; owner decisions of 2026-12-23).
- **Knockout rules.**
  - Extra time and penalties follow the stage's effective knockout rules (its override,
    else the season ruleset), read through the catalog facade `catalog.public`.
  - They are allowed only on a single-leg tie or on the last leg.
  - On a single-leg tie, extra time needs a level score, and penalties need a level score
    after extra time.
- **Idempotency and concurrency.**
  - A change whose checksum equals the current revision is dropped, and so is an identical
    fixture in an existing slot. A call with nothing left creates no release.
  - Updates carry `expected_version`: a stale one is a 409 `VERSION_CONFLICT`.
  - Matches are locked in id order, so publishers do not deadlock.

### Owner decisions (approved by the owner on 2026-12-23)

1. **The venue lives on the revision.** A venue change is a new revision, like a
   rescheduling.
2. **Corrections may bypass the status graph.** Only a release with cause `correction`
   may make a transition outside the table, or change a published result.
3. **Home/away designation is immutable.** It is part of the match identity. Fixing a
   swapped fixture takes a new match, and the old one is cancelled.
4. **Unknown filter ids return 200 with an empty list** on the list endpoint (02.3b), not
   404.
5. **An awarded result counts only with a score.** `counted` requires `finished` or
   `awarded` and regular-time goals.

## Consequences

- History is complete and cannot be rewritten through the application or raw SQL short
  of TRUNCATE. Standings and simulations can be recomputed exactly "as of" any release.
- Every write takes one global advisory lock, so publications are serialized. This is
  acceptable for the expected volume: batch ingestion, with each release holding many
  changes. If it ever becomes a bottleneck, the lock can be partitioned per competition.
- The projection duplicates a few revision columns. The deferred triggers keep it
  honest, at the cost of one extra read per changed row at COMMIT.
- The write service is internal: the public API stays read-only (02.3b adds
  `GET /matches`). Ingestion (Stage 03) and the admin CLI (02.5) call `publish_release`.
- Two-legged aggregates and away goals are checked by standings (Stage 04), not here.

## References

- [00-architecture.md §2](../00-architecture.md) (ADR-008), [02-domain.md](../02-domain.md)
- [ADR-007](ADR-007-versioned-immutable-rulesets.md) (rulesets),
  [ADR-016](ADR-016-list-pagination-contract.md) (pagination),
  [ADR-017](ADR-017-competition-structure.md) (stages, memberships, rounds)
- [docs/data-model.md](../data-model.md#matches-task-023a-revision-f9bcbf0100bc)
