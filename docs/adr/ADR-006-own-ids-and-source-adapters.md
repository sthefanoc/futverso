# ADR-006: Own identifiers, curated slugs and source adapters

- Status: Accepted
- Date: 2026-12-23

## Context

Futverso combines football data from several sources over many decades. Sources disagree
on club names, rename clubs, reuse names for different clubs and change their own IDs. The
baseline decision in [00-architecture.md §2](../00-architecture.md) is that Futverso owns
its identifiers and maps external IDs through adapters, and
[02-domain.md](../02-domain.md) adds that internal IDs are never derived from a name.
Task 02.1 creates the first catalog tables (`competition`, `ruleset`, `season`, `club`,
`club_alias`), so the identity rules have to be fixed now.

## Decision

- **Primary keys are UUIDv4.** The ORM generates them (`uuid.uuid4`) and the database has
  `gen_random_uuid()` as a server default for raw SQL. UUIDv7 would give index locality,
  but PostgreSQL 17 has no `uuidv7()` and Python 3.13 has no `uuid.uuid7`. Catalog
  tables are small, so v4 is enough. Revisit with PostgreSQL 18 or Python 3.14 for
  high-volume tables (matches, revisions).
- **Identifiers are never derived from names.** A club or competition keeps its UUID
  through every rename.
- **Slugs are curated public keys.** `competition.slug` and `club.slug` are supplied by a
  curator, never generated from the name. They are lowercase ASCII words separated by
  hyphens (`^[a-z0-9]+(-[a-z0-9]+)*$`, at most 80 characters) and unique per table. They
  appear in public URLs and there is no redirect mechanism yet, so they are treated as
  stable.
- **Homonyms are separate rows.** `club.canonical_name` is not unique. Two clubs with the
  same name in the same country are two rows with two slugs.
- **Aliases have no global unique constraint.** The same alias may point to several
  clubs. `club_alias.normalized_name` (NFKD, combining marks removed, case-folded,
  punctuation collapsed) is indexed for lookup. A club cannot have the same normalized
  alias twice with the same start date (`UNIQUE NULLS NOT DISTINCT`). Alias validity is
  an inclusive date range, and open ends match any date.
- **Source adapters and mappings come later.** `source`, `source_record`,
  `external_mapping` and `club_alias.source_id` arrive with the provenance task (02.4),
  and ingestion with Stage 03. Matching a source name to a club is an explicit mapping,
  never an automatic name match.

## Consequences

- Name lookups can return several clubs. Callers (ingestion, CLI) must disambiguate
  through an external mapping or a curator, never by picking the first result.
- Renaming a slug breaks public links until redirects exist (debt item).
- UUIDv4 primary keys index randomly. This is acceptable at catalog scale; high-volume
  tables are revisited when they are designed.

## References

- [docs/00-architecture.md §2 and §3](../00-architecture.md)
- [docs/02-domain.md](../02-domain.md)
- [docs/data-model.md](../data-model.md)
