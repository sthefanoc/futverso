---
title: "Is this season complete? Coverage and quality checks for football data"
slug: coverage-and-quality-checks
date: 2026-12-24
tags: [python, postgresql, sqlalchemy, data-quality, football]
summary: "How Futverso works out how many matches a season should have from its rules, checks the matches it has against that schedule, and says why a season is not ready to be called complete, using fictional data only."
status: draft
---

# Is this season complete? Coverage and quality checks for football data

## Context

Futverso now ingests fictional football feeds, reconciles them against its own matches and
publishes them as immutable revisions. What it could not say was whether a season was
*done*. A table built from 379 of 380 matches looks right and is wrong. So does a table
where one pair of clubs met three times and another pair never met.

This step adds a coverage report per season:

```json
{
  "status": "partial",
  "ready_for_certification": false,
  "reasons": [
    {"code": "SEASON_NOT_COMPLETED", "severity": "incomplete", "stage": null, "count": null},
    {"code": "FIXTURES_INCOMPLETE", "severity": "incomplete", "stage": "pontos-corridos", "count": 370},
    {"code": "SCORES_INCOMPLETE", "severity": "incomplete", "stage": "pontos-corridos", "count": 380},
    {"code": "NOT_CERTIFIED", "severity": "info", "stage": null, "count": null}
  ],
  "features": {
    "fixtures": {"expected_count": 380, "observed_count": 10, "status": "incomplete"},
    "scores": {"expected_count": 380, "observed_count": 0, "status": "incomplete"},
    "cards": {"required": false, "status": "not_collected"},
    "player_stats": {"status": "not_collected"}
  }
}
```

That is the fictional 2033 season after its first ten fixtures were ingested.

## The problem

1. **Where does "expected" come from?** A season's ruleset already states
   `scheduled_games_expected` (E), but not how the matches are arranged. Adding a schedule
   format to the ruleset would mean a schema v2 for every competition.
2. **Counts are not enough.** 380 matches can still hide a pair that met three times, a
   club playing twice in one round, or a home-and-away imbalance.
3. **Quality is more than the matches.** A season fed by a source whose licence was
   withdrawn, or with open ingestion errors, must not look complete either.
4. **The report must stay cheap.** It should cost the same for 10 matches as for 554.

## Alternatives

- **Store coverage in a table and update it on every publication.** Fast to read, but
  every release and every licence review would need to keep it in step. A wrong row is
  worse than no row.
- **A schedule format in the ruleset (schema v2).** Precise, but a large change for
  something E already implies in the common cases.
- **Only count matches.** Cheap, and blind to the problems that matter.

## Implementation

The report is computed on read. A new `coverage` module asks four facades for facts: the
catalog for stages, members, rounds and effective rulesets; matches for each match's
current state and the source records its revisions cite; provenance for the licence of
those sources; ingestion for the health of the scopes mapped to the season.

The schedule is derived from E. For a league with n clubs, a single round robin has
C(n, 2) pairs. If E is a positive multiple of that, the season is a round robin played
`k = E / C(n, 2)` times:

```python
elif stage.expected == 0 or stage.expected % pairs:
    add(ReasonCode.EXPECTED_NOT_ROUND_ROBIN)
else:
    expected, per_pair = stage.expected, stage.expected // pairs
    if stage.type == StageType.LEAGUE:
        size = len(stage.members)
        expected_rounds = per_pair * (size - 1 if size % 2 == 0 else size)
```

From k follow the other checks: no pair plays more than k times, no ordered pair more than
k / 2 times when k is even, no club twice in one round, and `k (n - 1)` rounds for an even
n (`k n` with a bye for an odd one). A knockout stage has E matches in ties of `legs`.

Every reason has a severity. *Blocking* means the data contradicts its rules or cannot be
published: an overplayed pair, a rejected source, an open ingestion error. *Incomplete*
means something is still missing: fixtures, scores, a season not marked completed. A
season with any blocking reason is `blocked`; otherwise it is `partial`. `complete` is
kept for a certified season, which arrives in the next task, so every report carries
`NOT_CERTIFIED`, and a season is ready for certification when that is its only reason.

The report also lists each source's contribution and ends with a SHA-256 of its canonical
JSON. The same data gives the same checksum, which a certification can pin.

The admin CLI gains `coverage show --season liga-ficticia-demo/2031`; `ingest report`
and `ingest approve` print a summary for the seasons their scope maps to.

## Tests

- Round robins are generated with the circle method for 4, 5, 20 and 24 clubs played once,
  twice and three times. Every one passes with no reason. Then each one is broken on
  purpose: a match removed, a match duplicated, home and away swapped, a round missing, a
  match moved out of its round, a score uncounted. Each mutation produces exactly the
  expected reasons. `rules.py` has 100% line and branch coverage.
- On the seeded demo data, 2031 (380 matches) and 2032 (552 league matches plus a
  two-legged playoff, one of them awarded) are `partial` and ready for certification;
  2033 is `partial` and not ready.
- Rejecting the demo source's licence turns 2031 `blocked` with `SOURCE_NOT_APPROVED`;
  the data version stays, the checksum changes.
- A statement listener counts 9 statements for 2031 and for 2032, and the CLI runs the
  same number for 10 matches and for 380. The 2032 report takes about 25 ms against a
  local PostgreSQL.

## Trade-offs

- **E is the only schedule input.** A competition whose regulation is not a k-fold round
  robin reads as `EXPECTED_NOT_ROUND_ROBIN` until a ruleset v2 can describe it.
- **Strict criteria.** There are no waivers: a ruleset whose tie-breakers need card data
  can never be ready while cards are not collected.
- **Computed on read** means the report always reflects the current data, but a past
  report is not kept. Certification will store a snapshot.

## Next steps

Certification and the public side: `coverage certify` and `coverage revoke`, a stored
snapshot that lapses when the data changes, and `GET /seasons/{id}/coverage` and
`GET /sources` for display-approved sources only.
