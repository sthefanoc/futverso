---
title: "Serving a season's structure: effective rulesets, group codes and integer cursors"
slug: stage-and-round-api
date: 2026-12-23
tags: [fastapi, postgresql, sqlalchemy, pagination, openapi]
summary: "Two read endpoints expose the stages of a season and the rounds of a stage. The stage payload resolves the effective ruleset and lists group codes in one batched query, and integer sort keys travel inside string cursors with a strict parser."
status: draft
---

# Serving a season's structure: effective rulesets, group codes and integer cursors

## Context

Task 02.2a stored the structure of a season: stages (league, group, knockout, playoff),
the clubs registered in the season, the clubs of each stage with an optional group code,
and ordered rounds. A stage may override the season's ruleset with another ruleset of the
same competition. Task 02.2b makes that structure readable through two endpoints on the
existing list contract (ADR-016):

- `GET /api/v1/seasons/{season_id}/stages`
- `GET /api/v1/stages/{stage_id}/rounds`

Every example and test below uses fictional competitions and clubs.

## Problem

Three details shaped the design.

1. **Which ruleset applies to a stage.** A client should not have to know that a `NULL`
   override means "inherit". It needs the ruleset that applies.
2. **Groups without a membership endpoint.** A group stage is one stage whose members
   carry `group_code` A, B, C… (ADR-017). A UI listing stages needs the group codes, but
   exposing membership rows is out of scope.
3. **Integer sort keys.** Stages and rounds are ordered by `sequence`, a smallint. The
   cursor format stores keys as strings, and Python's `int()` is lenient: it accepts
   `" 5"`, `"+5"`, `"05"` and non-ASCII digits such as `"٥"`.

## Alternatives

- **Ruleset:** return `ruleset_id` and let the client fall back to the season's ruleset,
  or return the effective ruleset. We return the effective `{id, version}` plus
  `ruleset_source` (`stage` or `season`), so the fallback rule lives in one place.
- **Groups:** a separate `GET /stages/{id}/groups` endpoint, or one query per stage, or
  one batched query for the page. We chose the batched query: one `SELECT DISTINCT
  stage_id, group_code … WHERE stage_id IN (…)` for the stages of the current page.
- **Integer keys:** change the cursor format to typed keys, or parse strictly. ADR-016 is
  accepted and its cursor holds strings, so we kept the format and parse the key with
  `^[1-9][0-9]{0,4}$` plus a smallint bound.

## Implementation

The stage list resolves the effective ruleset while building the page:

```python
views = [
    StageView(
        stage=row,
        ruleset=row.ruleset_override or season.ruleset,
        ruleset_source=(
            StageRulesetSource.STAGE
            if row.ruleset_override is not None
            else StageRulesetSource.SEASON
        ),
        groups=groups.get(row.id, ()),
    )
    for row in page.items
]
```

The cursor key parser rejects anything that is not a canonical positive smallint:

```python
_SEQUENCE_KEY = re.compile(r"[1-9][0-9]{0,4}")

def _sequence(value: str) -> int:
    if _SEQUENCE_KEY.fullmatch(value) is None or int(value) > _SMALLINT_MAX:
        raise InvalidCursorError
    return int(value)
```

Both cursors are bound to the parent id taken from the path (`{"season": …}` or
`{"stage": …}`), so the cursor is validated before any query runs. A cursor issued for one
season and replayed on another, or replayed with a different `type` filter, gets a 400
`INVALID_CURSOR`. An unknown season or stage is a 404, never an empty list.

The responses expose neither `stage.competition_id` (it only exists for the composite
foreign keys) nor membership rows nor timestamps. A test asserts this on the OpenAPI
schemas and on live responses.

`openapi.json` and the generated TypeScript client were regenerated in the same commit as
the endpoints; the client test checks that `ruleset_source` is typed as
`'season' | 'stage'` and `number` as `number | null`.

## Tests

Locally, on PostgreSQL 16.15 (CI runs 17.12):

- `make test-all`: 340 passed, 0 skipped, coverage 98.46%; the new read code is at 100%.
- A fictional 24-club league has 46 rounds. Walking them with `limit=7` took 7 pages and
  returned every round once, in the database's `ORDER BY sequence, id` order.
- A fictional cup (groups A to D, two-legged quarter-finals, a one-leg final) lists its
  three stages with `groups == ["A", "B", "C", "D"]` for the group stage, `[]` for the
  others, and the stage-level ruleset versions.
- Ten malformed sequence keys (`abc`, `0`, ` 5`, `+5`, `-1`, `05`, `1.0`, `٥`, `32768`,
  `99999`) and three replayed cursors are rejected with 400 before the database is
  touched: those tests run with no database at all.
- `make test-web`: 67 passed, 15 of them in the API client package.
- CI on the pull request (PostgreSQL 17.12): all ten jobs green, [run 51373690134](https://github.com/sthefanoc/futverso/actions/runs/51373690134).

## Trade-offs

- The effective ruleset is resolved per page in Python, which costs one extra
  `selectinload` for the overrides. That is cheap at catalog scale.
- `groups` is a summary. Clients that need the members of a group wait for a later
  endpoint.
- Keeping string cursor keys means every integer key needs a strict parser. The
  alternative, a cursor format change, would need a new ADR.

## Next steps

Task 02.3 adds matches: `match` references the stage, round, participations and venue
through the composite keys prepared in 02.2a, and `match_revision` records every change.
