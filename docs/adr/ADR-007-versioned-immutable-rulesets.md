# ADR-007: Versioned, immutable rulesets validated against a schema

- Status: Accepted
- Date: 2026-12-23

## Context

Points per result, tie-breakers, classification zones and knockout rules change between
editions of the same competition. The baseline decision in
[00-architecture.md §2](../00-architecture.md) is that rules belong to an edition, not to
code, and [02-domain.md](../02-domain.md) requires immutable rulesets stored as JSONB,
validated against a schema, with a checksum, and no silent default when a regulation does
not state a rule. Standings (Stage 04) and the simulator (Stage 06) will compute results
from these rows, so a stored ruleset must never change under them.

## Decision

- **One row per published version.** `ruleset(competition_id, version)` is unique. A
  season references exactly one ruleset of its own competition, enforced by the composite
  foreign key `season(ruleset_id, competition_id) → ruleset(id, competition_id)`.
  A correction is a new version, never an edit.
- **Configuration schema v1** (`futverso.modules.catalog.rules.RulesetConfigV1`): Pydantic,
  strict types, `extra="forbid"`, and no field defaults. Every key must be present.
  Optional rules are written explicitly as `null` or `[]`. Cross-field rules:
  - `win > draw >= loss`;
  - tie-breakers are unique and `draw_lots` is last;
  - `direct_encounter` is present exactly when `head_to_head` is a tie-breaker;
  - outcome slots do not overlap;
  - `data_requirements` keys are tie-breakers of the same ruleset.

  `schema_version` is `1`. v1 is provisional until Stage 04 consumes it; once rulesets
  exist in a shared database, any change means `schema_version: 2`.
- **Canonical form and checksum.** The stored `config` is the validated model dumped to
  JSON. The canonical bytes are `json.dumps(..., sort_keys=True, separators=(",", ":"),
  ensure_ascii=False, allow_nan=False)` in UTF-8. List order is kept and strings are not
  Unicode-normalized. Because the schema has no floats and only ASCII keys, these bytes
  equal RFC 8785 (JCS) output. `checksum` is the SHA-256 of those bytes in lowercase hex.
  PostgreSQL's `jsonb::text` is not used: its key order and whitespace are
  PostgreSQL-specific. The checksum covers `config` only, so identical rules have
  identical checksums. The regulation reference lives in the immutable `regulation_uri`
  column (`https://` only).
- **Registration is idempotent.** Registering an existing `(competition_id, version)` with
  the same checksum returns the existing row. A different checksum is a
  `VERSION_CONFLICT` (409).
- **Immutability in two layers.**
  - The trigger `trg_ruleset_immutable` (function `catalog_ruleset_immutable()`) rejects
    every `UPDATE` and `DELETE` with SQLSTATE 23000, which SQLAlchemy surfaces as
    `IntegrityError`. It applies to every client, not only the application.
  - The application has no update or delete path for rulesets.

  `TRUNCATE` and `DROP` are not row operations: they stay available to migrations and
  administrators. Revoking `UPDATE`/`DELETE` from the application role is added when
  least-privilege roles exist.
- `ruleset` has `created_at` and no `updated_at`.

## Consequences

- Stored results computed with a ruleset can always be reproduced, and the checksum
  proves which rules were used.
- A typo in a published ruleset needs a new version and a season pointing to it.
- Exotic historical rules (for example, extra points for shoot-out wins) need
  `schema_version: 2`.
- Test databases are cleaned with `TRUNCATE`, which the row trigger does not block.

## References

- [docs/00-architecture.md §2](../00-architecture.md)
- [docs/02-domain.md](../02-domain.md)
- [docs/04-standings.md](../04-standings.md) (consumer of tie-breakers)
- [RFC 8785, JSON Canonicalization Scheme](https://www.rfc-editor.org/rfc/rfc8785)
