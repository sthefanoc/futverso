---
title: "Paginating football fixtures when half the kickoff times are unknown"
slug: match-list-api
date: 2026-12-23
tags: [fastapi, postgresql, pagination, api-design, openapi, typescript]
summary: "How Futverso lists matches in kickoff order with keyset cursors when some matches have an exact time, some only a date and some no date at all, why each cursor key is parsed with a strict grammar, and why one REPEATABLE READ snapshot keeps the page and its dataset version consistent."
status: draft
---

# Paginating football fixtures when half the kickoff times are unknown

## Context

Task 02.3a gave Futverso immutable match revisions, published in numbered dataset
releases. Task 02.3b adds the first read API over them: `GET /api/v1/matches` and
`GET /api/v1/matches/{match_id}`, plus the generated TypeScript client the web app uses.

Every example here is fictional: country `ZZ`, invented clubs, `.example` URLs.

## The problem

A fixture list sounds trivial: sort by kickoff and page through it. Real football
calendars make it harder.

- Some matches have an exact kickoff (`2031-08-08T23:30:00Z`).
- Some have a date but no time yet. Broadcasters often confirm times only a few weeks ahead.
- Some have no date at all, such as a postponed match waiting for a new slot.

An `ORDER BY scheduled_at` puts the unknowns wherever the database puts `NULL`. An offset
page (`?page=3`) skips or repeats rows when a release moves a match between two
requests. And a client that holds the time of a match without the release it came from
cannot say which version of the fixture list it showed.

## Approach

### One sort key that is never null

02.3a already stores two generated columns on `match`:

- `sort_on` is the local date, or `9999-12-31` when the date is unknown;
- `sort_at` is the exact kickoff, or `9999-12-31 23:59:59.999999 UTC` when there is no time.

Ordering by `(sort_on, sort_at, id)` puts the timed matches of a day first, then the
date-only matches of that day, then every match with no known date. The `id` breaks
ties, so the order is total and a keyset cursor can resume from it:

```python
statement = (
    _current()
    .where(tuple_(Match.sort_on, Match.sort_at, Match.id) > after)
    .order_by(Match.sort_on, Match.sort_at, Match.id)
    .limit(fetch)
)
```

There is one index for that triple and no `NULLS LAST` clause to remember.

### Cursor keys with a grammar, not a parser

The cursor follows the project's existing contract (ADR-016): an unsigned base64url JSON
token, bound to the list's scope and to a fingerprint of its filters. It now carries
three typed keys: a date, a timestamp and a UUID.

Python's own parsers are lenient. `date.fromisoformat` takes several spellings, and
`datetime.fromisoformat` takes any offset. Two spellings of one key could then resume a
page in two different places. So each key must first match an exact pattern and is only
then parsed:

```python
_DATE_KEY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_TIMESTAMP_KEY = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z"
)
```

The pattern uses `[0-9]`, not `\d`. In Python, `\d` also matches Arabic-Indic and
full-width digits. The timestamp must be UTC with exactly six fractional digits. A UUID
key must be the canonical lowercase form, so `str(uuid.UUID(key)) == key`. The sort
sentinels are valid keys, because a page can end on a match with no date.

### One snapshot per page

The list response returns `meta.dataset_version`, the latest release, so a client knows
which data it shows. Reading that number and the page in two statements under the
default `READ COMMITTED` level can mix data: a release committed between the two reads
gives a page from one version labelled with another. Each list request therefore opens
its transaction at `REPEATABLE READ`. This has to happen before the first statement:

```python
await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
```

SQLAlchemy restores the pooled connection's level when the session ends. An integration
test checks this: a second session on the same single-connection pool sees
`read committed` again.

### A response shape that keeps the football meaning

- `kickoff` is `{precision, local_date, at}`, so `date_only` and `unknown` are explicit
  rather than guessed from nulls.
- `score`, `extra_time` and `penalties` are separate pairs. A one-leg final that ends
  1-1, 0-0 in extra time and 5-4 on penalties reads as exactly that. Penalties are never
  added to goals.
- `home` and `away` carry the participation id and the club id. The club id is looked up
  in one batched query through the catalog's public facade, because the matches module
  may not import catalog internals.
- `revision` carries `version`, `dataset_version`, `observed_at` and `published_at`.

Internal columns stay out of the schema: `slot`, `checksum`, `note`, the sort columns
and the row timestamps. A test walks the OpenAPI document to keep it that way.

The filters are `season_id`, `stage_id`, `round_id`, `club_id` (home or away), `status`,
and an inclusive `from`/`to` on the local date. As the owner decided, unknown filter ids
return `200` with an empty list, not a 404. `from` after `to` is a 422. The Python
attribute is `from_`, and a test checks that `?from_=` is rejected like any other
unknown parameter.

## Results

All of these come from the local runs recorded in `docs/development-progress.md`:

- **Keyset walk.** 30 matches with mixed kickoffs were read at `limit=7`. The walk took 5
  pages and returned each match exactly once, in the same order as
  `SELECT id FROM match ORDER BY sort_on, sort_at, id`. The 6 matches with no date came
  last, and the date-only matches followed the timed ones of their day.
- **Cursor strictness.** 27 key cases are rejected or accepted as intended. Ten forged or
  replayed cursors return `400 INVALID_CURSOR`: a cursor with two keys, one with
  millisecond precision, one with a `+00:00` offset, one with an upper-case UUID, and
  cursors replayed under another filter or scope.
- **Suite.** 523 tests passed with 98.80% coverage. Every new API module is at 100%. The
  new tests passed in 3 consecutive runs.
- **Contract.** There are two new paths and seven new schemas. `openapi.json` grew from
  2,211 to 2,806 lines and the generated client from 1,296 to 1,575. Both are generated
  and checked in CI.

## Trade-offs

- **The sentinels are part of the cursor.** Changing them would invalidate open cursors.
  That is acceptable: cursors are short-lived by contract, and a 400 asks the client to
  restart.
- **`from`/`to` exclude undated matches.** "Matches between two dates" cannot include a
  match without a date. A client that wants those asks without a date filter.
- **The club filter does an extra lookup.** It first resolves the club's participations
  through the catalog facade, then filters on them. This keeps the module boundary at
  the cost of one indexed query.
- **`REPEATABLE READ` for a read.** A read-only snapshot has no write conflicts to retry.
  Its only cost is that the transaction must start with that level.

## Next steps

Task 02.4 adds sources, source records and external mappings. Every match revision will
then say which provider observed it.
