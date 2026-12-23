---
title: "Modeling a football catalog where names lie and rules must never change"
slug: catalog-schema-and-immutable-rulesets
date: 2026-12-23
tags: [postgresql, sqlalchemy, alembic, pydantic, data-modeling, football]
summary: "The first Futverso domain tables: UUID identities that survive renames, homonymous clubs, aliases without a global unique constraint, and competition rulesets that are validated against a strict schema, checksummed over a canonical JSON form and made immutable by a PostgreSQL trigger."
status: draft
---

# Modeling a football catalog where names lie and rules must never change

## Context

Stage 01 gave Futverso a running FastAPI service, a database with an empty migration
baseline, workers and CI. Stage 02 models football itself. Task 02.1a creates the tables
everything else will reference: `competition`, `ruleset`, `season`, `club` and
`club_alias`. There is no HTTP endpoint yet; the read API is the next task. All the data
in this post is fictional: the country code `ZZ` (user-assigned in ISO 3166, so it is no
real country), clubs like "Estrela Fictícia FC", and regulation links under
`regulations.example`.

## The problem

Two facts about football data drive the design.

**Names are not identities.** Clubs get renamed, two clubs can share a name, and
different sources spell the same club differently. If an identifier is derived from a
name, a rename breaks every reference and a homonym silently merges two histories.

**Rules change between editions, and results depend on them.** Points per win,
tie-breakers and relegation zones vary over time. A standings table computed last year
must be reproducible today, so the rules it used can never change in place.

## Identity: UUIDs, curated slugs, homonyms and aliases

Every table has a UUID primary key. The ORM generates UUIDv4 and the database has
`gen_random_uuid()` as a server default for raw SQL. UUIDv7 would index better, but
PostgreSQL 17 has no `uuidv7()` and Python 3.13 has no `uuid.uuid7`; at catalog scale,
v4 is fine (ADR-006).

Slugs are public keys for URLs, but they are supplied by a curator and checked with a
`CHECK` constraint instead of being generated from a name:

```python
SLUG_CHECK = r"slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'"
```

`club.canonical_name` has **no** unique constraint. Two clubs called "Estrela Fictícia
FC" are two rows with two slugs. Aliases go further: the same alias may belong to
several clubs, so `club_alias.normalized_name` has an index but no global unique
constraint. What *is* forbidden is the same club having the same alias twice with the
same start date. `NULL` start dates must collide too, which PostgreSQL 15+ supports
directly:

```python
UniqueConstraint(
    "club_id", "normalized_name", "valid_from", postgresql_nulls_not_distinct=True
)
```

Alembic 1.20 autogenerates this option and `alembic check` reports no drift, even with
the test suite's `filterwarnings = ["error"]`.

The normalized name is a lookup key: NFKD, combining marks dropped, `casefold()`, and
every run of punctuation collapsed to one space. "Atlético-Fictício F.C." becomes
`atletico ficticio f c`, and full-width digits fold to ASCII. A lookup returns *every*
matching club, so the homonym problem is visible to the caller instead of hidden by a
`LIMIT 1`.

## Rules: a strict schema with no defaults

The ruleset configuration is a Pydantic model with `strict=True`, `extra="forbid"` and
**no defaults**. A regulation that does not state a rule is rejected, not completed with
a guess; optional rules must be written explicitly as `null` or `[]`. Cross-field rules
live in a model validator:

```python
if ("head_to_head" in tie_breakers) != (self.direct_encounter is not None):
    msg = "direct_encounter is required exactly when head_to_head is a tie-breaker"
    raise ValueError(msg)
```

Strict mode matters here. Without it, `3.0`, `True` and `"3"` would all be accepted as
three points. The tests check 22 invalid configurations, including floats, booleans,
strings, tuples, unknown keys, a missing key, `schema_version` 2, overlapping
classification slots and `draw_lots` placed before another tie-breaker. Validation errors
report location, message and type, never the submitted value.

## The checksum: why not `jsonb::text`

A checksum is only useful if the same rules always produce the same bytes. Three
alternatives were considered:

- **PostgreSQL `jsonb::text`.** Its key order (shorter keys first) and spacing are
  PostgreSQL-specific, so any other tool computing the checksum would have to imitate
  them.
- **Hashing the raw input.** Two equivalent files with different key order or whitespace
  would get different checksums.
- **A canonical serialization of the validated model.** This is what Futverso does:

```python
json.dumps(
    config.model_dump(mode="json"),
    sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False,
).encode("utf-8")
```

The schema allows no floats and every key is ASCII, so for every valid configuration
these bytes are the same as RFC 8785 (JCS). The golden test pins
`df0753a2409f871d3b138ba2d89d4627e8494b084b5cdd68821bc3f68d6deafd` for the fixture. The
same digest comes out of `jq -cS . | tr -d '\n' | sha256sum` on the canonical bytes, an
independent check outside Python. Another integration test reads the JSONB back from
PostgreSQL, re-validates it and recomputes the checksum.

## Immutability: trigger, privileges or application code

Options for "a ruleset never changes":

| Option | Protects against | Cost |
|---|---|---|
| No update method in the application | Application bugs | Nothing stops `psql` or a future script |
| `REVOKE UPDATE, DELETE` | Every client using the app role | Needs separate application and migration roles, which do not exist yet |
| A `BEFORE UPDATE OR DELETE` trigger | Every client | A few lines of plpgsql in the migration |

Futverso uses the trigger now and the application layer as a second guard; the
`REVOKE` is recorded as debt for when least-privilege roles exist (ADR-007):

```sql
CREATE FUNCTION catalog_ruleset_immutable() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'ruleset rows are immutable'
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$
```

SQLSTATE `23000` was chosen on purpose: psycopg maps it to
`IntegrityConstraintViolation`, and SQLAlchemy wraps that as `IntegrityError`, the same
family as every other constraint. The tests confirm it for raw SQL (`UPDATE` of two
different columns and `DELETE`) and for the ORM (modifying an attribute, deleting an
object). Row triggers do not fire on `TRUNCATE`, so test databases can still be cleaned
cheaply.

A season must use a ruleset of its own competition. Instead of checking that in code,
`ruleset(id, competition_id)` is unique and `season` references both columns:

```python
ForeignKeyConstraint(
    ["ruleset_id", "competition_id"],
    ["ruleset.id", "ruleset.competition_id"],
    name="fk_season_ruleset_id_competition_id_ruleset",
)
```

## Errors that do not leak input

Services own transactions. When PostgreSQL rejects a row, the service reads the
constraint name from `exc.orig.diag.constraint_name` and raises a domain error with a
fixed text: `SLUG_CONFLICT`, `VERSION_CONFLICT`, `RULESET_COMPETITION_MISMATCH` and so
on, raised `from None` so the PostgreSQL message (which can quote input) never travels
with it. A value longer than its column raises a `DataError` instead of an
`IntegrityError`; the first test run showed that, and it is now mapped too.
Re-registering the same ruleset version with the same checksum, regulation link and
effective date returns the existing row; any difference is a `VERSION_CONFLICT`. The
self-review caught the first version comparing only the checksum. Four concurrent
registrations of the same version end with one row.

## A naming-convention change while it was still free

The Stage 01 convention named unique constraints after their first column only. The
first time two unique constraints start with `competition_id`, they would collide. The
convention now uses `column_0_N_name`, which spells every column
(`uq_ruleset_competition_id_version`). Changing it was free because the baseline created
no objects; a unit test keeps every constraint and index name unique and under
PostgreSQL's 63-character limit.

## Results

All run locally against PostgreSQL 17.12 and Redis 8:

- `make test-all`: 217 tests passed, 0 skipped, 97% coverage (catalog modules 94 to 100%).
- The 37 integration tests passed in three consecutive runs.
- `make migrate`, `make migrate-check` and a manual downgrade to the baseline and back
  passed. After the downgrade only `alembic_version` remains, with no trigger or function.
- `openapi.json` is unchanged: this task adds no endpoint.

CI on the pull request head ran the same suite against PostgreSQL 17.12: all ten jobs
succeeded, including the full Docker Compose smoke test, which migrates a fresh database
to the catalog head.

## Trade-offs and next steps

- Ruleset schema v1 is provisional until standings (Stage 04) consume it. Once rulesets
  exist in a shared database, any change becomes `schema_version: 2`.
- Slugs have no redirects, so they are treated as stable.
- UUIDv4 will be revisited for high-volume tables such as matches.

Next is 02.1b: a keyset pagination contract and the read-only catalog API, followed by
stages, rounds and matches.
