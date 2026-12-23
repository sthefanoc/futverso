---
title: "Paginating a football catalog without offsets, totals or user-chosen columns"
slug: catalog-read-api
date: 2026-12-23
tags: [fastapi, postgresql, sqlalchemy, pagination, openapi, typescript]
summary: "Futverso's first list endpoints: a keyset pagination contract with opaque cursors bound to the endpoint and its filters, strict query parameters that reject unknown names, Problem Details for every error, and a TypeScript client regenerated from the OpenAPI artifact in the same commit."
status: draft
---

# Paginating a football catalog without offsets, totals or user-chosen columns

## Context

Task 02.1a stored the catalog: competitions, immutable rulesets, seasons, clubs and their
aliases. Nothing could read it over HTTP yet. Task 02.1b adds six read-only endpoints
under `/api/v1`, and with them the first list contract of the project. Every later stage
(stages and rounds, matches, standings, history) will add lists, so the contract matters
more than these six routes.

## The problem

A list endpoint looks trivial until data starts arriving while someone pages through it.
`LIMIT 25 OFFSET 50` skips or repeats rows when a club is inserted before the current
page, and it gets slower the deeper the page. Letting the client pick `sort=` or pass any
filter is the classic way to end up with an index nobody planned for, or with a column
name in a query. And a typo in a filter (`?contry_code=ZZ`) silently returns the whole
table.

## Alternatives considered

- **Offset pagination.** Simple and gives "page 3 of 12", but unstable under inserts and
  linear in depth. Rejected.
- **Keyset pagination with a raw `after_id` parameter.** Stable, but leaks the sort keys
  into the API: the client has to know that clubs are ordered by `(slug, id)` and send
  both. Changing the order later breaks clients.
- **Signed cursors (HMAC).** Prevents tampering, but the cursor holds nothing secret and
  its keys only ever become bound parameters. Tampering can only move the page position
  in data the caller can already list. A signing key would be one more secret to rotate
  for no protection.
- **Opaque, unsigned keyset cursors bound to endpoint and filters.** Chosen
  ([ADR-016](../adr/ADR-016-list-pagination-contract.md)).

## Implementation

Every list returns the same envelope, with a concrete schema per resource so the OpenAPI
names stay stable:

```json
{"items": [...], "next_cursor": "eyJ2IjoxLCJzIjoiY2x1YnM6c2x1Zy1hc2Mi...", "meta": {"limit": 25}}
```

The cursor is base64url of compact JSON: a version, the endpoint scope (`clubs:slug-asc`),
a fingerprint of the filters it was issued for and the sort keys of the last row:

```python
def encode_cursor(scope: str, filters: Mapping[str, object], keys: Sequence[str]) -> str:
    payload = {"v": CURSOR_VERSION, "s": scope, "f": _fingerprint(filters), "k": list(keys)}
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
```

Decoding checks everything before any query runs: length (512 characters at most), strict
base64url (`validate=True`, so stray characters are not silently dropped), the exact key
set, version, scope, fingerprint, and the number and type of keys. Any failure is the same
400 `INVALID_CURSOR` Problem Details with a fixed detail, so the response never echoes
the token. The page size is deliberately not part of the fingerprint: a client may ask
for 2 rows after receiving a cursor from a page of 1.

The repository turns the keys into a row comparison that matches `ORDER BY` exactly, so
paging follows whatever collation the database uses:

```python
if after is not None:
    query = query.where(tuple_(Club.slug, Club.id) > tuple_(*after))
result = await session.scalars(query.order_by(Club.slug, Club.id).limit(fetch))
```

The read service asks for `limit + 1` rows; only when the extra row exists does it encode
a cursor from the last row it returns. Seasons sort by `label` descending, with `<`
instead of `>`.

Query parameters are Pydantic models with `extra="forbid"`, used as
`Annotated[ClubQuery, Query()]`. An unknown name is a 422 that names it:

```json
{"loc": ["query", "colour"], "msg": "Extra inputs are not permitted", "type": "extra_forbidden"}
```

Slugs in paths are validated by pattern (a malformed slug is 422, an unknown one is 404),
ids are UUIDs, and an unknown competition gets a 404 on its seasons list instead of an
empty array. Each route declares its own 400 and 404 responses through a small helper,
`problem_responses(400, 404)`, so the OpenAPI document lists exactly the errors a route
can return, all under `application/problem+json`.

The DTOs are separate from the ORM models (ADR-003). Timestamps and the alias
`normalized_name` never leave the API, and a test asserts that no catalog schema in the
OpenAPI document has those properties. The season detail returns the full ruleset,
re-validated as `RulesetConfigV1`, with its checksum, so a client can verify it.

`openapi.json` and the generated `schema.gen.ts` are regenerated in the same commit as the
API change. The TypeScript client now types `GET /api/v1/competitions` end to end, and a
Vitest test checks that `category` is the literal union of the five categories and that
`schema_version` in a season detail is the literal type `1`.

## Tests and results

All data is fictional (country `ZZ`, `.example` URIs, clubs such as "Estrela Fictícia
FC").

- Cursor codec: 23 unit tests (round trip, filter-order independence, malformed and
  tampered tokens, scope and filter binding).
- Requests rejected before the database: 23 API tests (17 kinds of 422, including unknown
  parameters, lowercase country codes and oversized slugs, plus one that checks the unknown
  parameter is named; 5 kinds of 400 cursor errors). No error echoes the submitted value.
- Against PostgreSQL 17.12: 14 integration tests for the API. Walking 30 clubs with `limit=7` returns
  every club exactly once, in five pages, in the same order as `SELECT slug FROM club
  ORDER BY slug, id` on the same database (not compared with Python's `sorted`, whose
  ordering can differ from the collation). A cursor replayed with a different filter is a
  400, and so is a seasons cursor replayed on another competition; homonymous clubs are separate items; season detail returns the stored config and a
  checksum equal to the stored one.
- Full suite: 279 passed, 0 skipped; coverage 98.17% in CI ([run 51362497120](https://github.com/sthefanoc/futverso/actions/runs/51362497120), all ten jobs green), with every catalog read module at 100%. Web: 13 api-client tests and 67 workspace tests pass, and `make client-check`
  confirms the committed client matches `openapi.json`.

One surprise: coverage had been under-reporting async database code. SQLAlchemy's async
API runs ORM work in greenlets, and without `concurrency = ["thread", "greenlet"]` in the
coverage configuration every line after an `await` that reached the database showed as
missed. With it, the read services went from 75% to 100% with no new test.

## Trade-offs

- No total counts and no "jump to page N". If a screen needs a total, it gets an explicit,
  cached count.
- Changing an endpoint's sort or filters invalidates outstanding cursors (400, restart from
  the first page). Acceptable for short-lived tokens; a format change bumps `v`.
- No name search on `/clubs` yet. Searching aliases well needs a decision on trigram or
  full-text indexes, which can wait for a screen that needs it.
- The API is unauthenticated and has no caching headers yet (ETag and `Cache-Control`
  come later).

## Next steps

Task 02.2 adds stages, participations, rounds and venues, with the first read endpoints
below a season, all on the same pagination contract.
