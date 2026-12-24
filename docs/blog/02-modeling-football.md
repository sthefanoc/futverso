---
title: "Modeling football competitions beyond a 38-round league"
slug: modeling-football
date: 2026-12-24
tags: [postgresql, data-modeling, sqlalchemy, football, temporal-data, immutability]
summary: "What Futverso's Stage 02 schema had to get right before any real data arrives: competitions whose format changes every season, results that are corrected, postponed and awarded, and a history that can be replayed at any published version. Eighteen tables, the invariants PostgreSQL enforces, and a fictional dataset that exercises them."
status: draft
---

# Modeling football competitions beyond a 38-round league

## Context

It is tempting to model a national league as "20 clubs, 38 rounds, 3 points for a win" and
move on. Real competition histories break that shape every few years: the number of clubs
changes, a season adds a playoff, a regulation changes the tie-breakers, a court deducts
points and an appeal gives them back, a match is postponed for months, a result is
corrected or awarded after the fact. Futverso's later stages (standings, a historical
comparator, a simulator, prediction games) all depend on reproducing *what was known at a
given moment*, not only what is true today.

Stage 02 built the domain model before any real data source is allowed in. Until the
Stage 03 licence gate, every row in the repository is fictional (country `ZZ`, URLs under
`.example`). This post walks through the schema, the invariants, how identity works and how
time is modelled. It ends with a seeded database that exercises all of it.

## The problem

Four requirements pulled against the obvious design:

1. **The format is data.** The number of clubs, rounds, stages and legs, the scoring and the
   tie-breakers vary per season and per stage; nothing in the code may assume 38.
2. **History is append-only.** A correction must not overwrite the result a previous
   standings snapshot was computed from.
3. **Identity is ours.** Source ids, names and slugs change; two clubs can share a name.
4. **Every published fact has a provenance and a version.** A source whose licence is
   not approved cannot publish anything.

## The schema

Eighteen tables in five migrations. The consolidated diagram from
[`docs/data-model.md`](../data-model.md), simplified here:

```mermaid
erDiagram
    competition ||--o{ ruleset : "has versions"
    competition ||--o{ season : "has editions"
    ruleset ||--o{ season : governs
    ruleset |o--o{ stage : overrides
    season ||--o{ stage : contains
    season ||--o{ participation : registers
    club ||--o{ participation : enters
    stage ||--o{ stage_membership : "has members"
    participation ||--o{ stage_membership : "plays in"
    stage ||--o{ round : orders
    stage_membership ||--o{ match : "home / away"
    round |o--o{ match : groups
    match ||--|{ match_revision : "is revised by"
    dataset_release ||--o{ match_revision : publishes
    dataset_release ||--o{ point_adjustment : publishes
    stage_membership ||--o{ point_adjustment : receives
    source ||--o{ source_record : records
    source_record |o--o{ match_revision : supports
    source ||--o{ external_mapping : maps
```

Three layers:

- **Catalog and structure.**
  - `competition`, `season`, `club`, `club_alias` and an immutable, versioned `ruleset`.
  - `stage`: league, group, knockout or playoff, each with an optional ruleset override.
  - `participation`: a club in a season.
  - `stage_membership`: a participation in a stage, with `group_code` for groups.
  - `round` and `venue`.
- **Results.**
  - `match` is the identity of a fixture.
  - Each observed state of a match is an immutable `match_revision`, published in a gapless `dataset_release`.
  - `point_adjustment` follows the same release model.
- **Provenance.**
  - `source` carries a licence status and one flag per allowed use.
  - `source_record` holds an observed payload or its checksum.
  - `external_mapping` maps an external id to our UUID through a reviewed lifecycle.
  - `outbox_event` (in `core`) announces each release in the same transaction.

## Invariants the database enforces

Services validate first and return fixed-text domain errors. Every rule that protects
history is also a PostgreSQL constraint or trigger, so a second writer (a Stage 03 adapter,
a hurried script) cannot bypass it.

- **Composite foreign keys keep both ends in the same scope.**
  - A match's participants reference `stage_membership(stage_id, participation_id)`, so a club that is not in the stage cannot play in it.
  - A match's round references `round(id, stage_id)`.
  - A season's ruleset references `ruleset(id, competition_id)`.
  - An adjustment references the member and the round of the same stage.
- **Immutable rows are guarded by triggers.** A refused `UPDATE` or `DELETE` fails with SQLSTATE 23000:
  - `ruleset`, `dataset_release`, `match_revision` and `point_adjustment` are never updated or deleted.
  - `source_record` allows only a purge of its payload.
  - `external_mapping` allows only its lifecycle transitions.
- **The current-revision pointer is checked at COMMIT.** `match` holds a projection of its
  latest revision (status, kickoff, precision) for cheap list queries. A deferred
  constraint trigger verifies that the pointer names the latest revision of *this* match
  and that every copied column matches it.
- **Scores are checked where they live.**
  - Goals are non-negative.
  - A finished match has regular-time goals.
  - Extra-time and penalty columns come in pairs.
  - A finished shoot-out has a winner.
  - Only a finished or awarded match with a score can be `counted`.
- **The status graph is code, and corrections are explicit.** A later revision must follow
  `TRANSITIONS`; a correction release may leave it. Since 02.4a an award over a played
  match is correction-only (an owner decision):

```python
    # An award over a played match is a correction (owner decision, 2026-12-23).
    S.FINISHED: frozenset({S.FINISHED}),
    S.AWARDED: frozenset({S.AWARDED, S.FINISHED}),
```

The reverse, `awarded → finished`, is still allowed outside corrections. It is
owner-approved debt for a short Stage 03/04 task.

## Identity

- **Our own UUIDs everywhere.** No primary key is derived from a name or a source id.
- **Slugs are stable public keys.**
- **Homonyms are separate rows.** Aliases have validity dates and no global uniqueness.
- **External ids live in `external_mapping`,** with one active mapping per
  `(source, type, external_id)`.
  - A mapping starts `proposed` and is confirmed by a named reviewer; nothing is confirmed by name similarity.
  - Rejected and retired rows stay as history.
- **Matches have no global `(home, away)` uniqueness.** Replays, rescheduled fixtures and
  playoff legs exist, so deduplication uses a per-stage `slot`.
- **Round and home/away are part of the immutable match identity,** so ingestion creates
  rounds first.

## Time

Three clocks, kept apart:

- **`observed_at`:** when a source saw the fact.
- **`published_at`:** on `dataset_release`; when Futverso published it.
- **The kickoff:** `scheduled_at`, `local_date` and an explicit `time_precision` (`exact`,
  `date_only` or `unknown`). A date-only fixture is not a timestamp at midnight.

Every read can be replayed "as of" a dataset version. This is the repository function
standings will build on (02.3a):

```python
async def stage_revisions_as_of(
    session: AsyncSession, stage_id: uuid.UUID, dataset_version: int
) -> Sequence[MatchRevision]:
    result = await session.scalars(
        select(MatchRevision)
        .join(Match, Match.id == MatchRevision.match_id)
        .where(Match.stage_id == stage_id, MatchRevision.dataset_version <= dataset_version)
        .ext(distinct_on(MatchRevision.match_id))
        .order_by(MatchRevision.match_id, MatchRevision.dataset_version.desc())
    )
    return result.all()
```

The unique `(match_id, dataset_version)` constraint serves this query, scanned backwards.
The specification asked for a separate descending index, but a B-tree does not need one.

## A worked example: the demo seed

`make seed-demo` (02.5a, [ADR-021](../adr/ADR-021-admin-cli-and-demo-seed.md)) loads a
fictional league through the same services, licence gate and outbox that real data will use.
The output below is real, from a fresh PostgreSQL 16 database on 2026-12-24.

- **Timing:** the first run took 14.6 s. A second run took 1.5 s and published nothing.
- **Totals:** 934 matches, 1,871 revisions, 12 releases and 12 outbox events.

**Two editions with different shapes.** 20 clubs play 38 rounds, then 24 clubs play 46,
plus a two-legged playoff. None of those numbers appears in `futverso/modules`:

```text
 season |      stage      |  type   | clubs | rounds | matches
--------+-----------------+---------+-------+--------+---------
 2031   | pontos-corridos | league  |    20 |     38 |     380
 2032   | pontos-corridos | league  |    24 |     46 |     552
 2032   | playoff         | playoff |     2 |      2 |       2
(3 rows)
```

**A postponed match keeps every revision.** Slot `r30-m01` in 2031 is postponed in
release 3, rescheduled to a new date in release 4 and played in release 5:

```text
 version | release |  status   | precision | local_date | hg | ag
---------+---------+-----------+-----------+------------+----+----
       1 |       1 | scheduled | exact     | 2031-10-26 |    |
       2 |       3 | postponed | exact     | 2031-10-26 |    |
       3 |       4 | scheduled | exact     | 2031-12-24 |    |
       4 |       5 | finished  | exact     | 2031-12-24 |  2 |  0
(4 rows)
```

**A correction is a new revision, not an update.** Release 6 (`cause = correction`)
changes a published 1–1 into 2–1. Release 2 still says 1–1:

```text
 version | release |  status   | hg | ag
---------+---------+-----------+----+----
       1 |       1 | scheduled |    |
       2 |       2 | finished  |  1 |  1
       3 |       6 | finished  |  2 |  1
(3 rows)
```

**Adjustments have a lineage.**
- In 2031, a −3 deduction is amended to −6: a new row supersedes the old one.
- In 2032, a −4 deduction is revoked on appeal.

Nothing is updated in place:

```text
 release | action | points | effective_on | supersedes | season
---------+--------+--------+--------------+------------+--------
       3 | apply  |     -3 | 2031-10-26   | f          | 2031
       4 | apply  |     -6 | 2031-12-21   | t          | 2031
       8 | apply  |     -4 | 2032-06-20   | f          | 2032
      10 | revoke |        | 2032-12-12   | t          | 2032
(4 rows)
```

**Any version can be replayed.** The 2031 season as of each release: the 380 fixtures,
then half the results, the postponement, the rescheduled fixture, and finally the
complete season. The query picks each match's latest revision at or before the release:

```sql
SELECT v.release,
       count(*) FILTER (WHERE r.status = 'finished')  AS finished,
       count(*) FILTER (WHERE r.status = 'scheduled') AS scheduled,
       count(*) FILTER (WHERE r.status = 'postponed') AS postponed
FROM generate_series(1, 6) AS v(release)
JOIN match m ON true
JOIN season se ON se.id = m.season_id AND se.label = '2031'
JOIN LATERAL (SELECT * FROM match_revision x
              WHERE x.match_id = m.id AND x.dataset_version <= v.release
              ORDER BY x.dataset_version DESC LIMIT 1) r ON true
GROUP BY v.release ORDER BY v.release;
```

```text
 release | finished | scheduled | postponed
---------+----------+-----------+-----------
       1 |        0 |       380 |         0
       2 |      190 |       190 |         0
       3 |      379 |         0 |         1
       4 |      379 |         1 |         0
       5 |      380 |         0 |         0
       6 |      380 |         0 |         0
(6 rows)
```

**Homonyms are separate clubs,** told apart by state:

```text
    canonical_name     |     slug      | state_code
-----------------------+---------------+------------
 Esporte Clube Lumiara | ec-lumiara-aa | AA
 Esporte Clube Lumiara | ec-lumiara-bb | BB
(2 rows)
```

**The playoff keeps each phase of the score.** The second leg went to extra time (0–0)
and a shoot-out. Penalties are stored apart from goals and never count as goals:

```text
 slot  | leg | hg | ag | het | aet | hp | ap |  status
-------+-----+----+----+-----+-----+----+----+----------
 ida   |   1 |  1 |  0 |     |     |    |    | finished
 volta |   2 |  1 |  0 |   0 |   0 |  4 |  3 | finished
(2 rows)
```

**The API walk uses only ids from responses.** The walk goes `/competitions` →
`/competitions/liga-ficticia-demo/seasons` → `/seasons/{id}/stages` →
`/stages/{id}/rounds` → `/matches?round_id=…`. It returns that second leg (ids omitted):

```json
{
  "leg": 2,
  "status": "finished",
  "kickoff": {"precision": "exact", "local_date": "2032-12-26", "at": "2032-12-26T22:00:00Z"},
  "score": {"home": 1, "away": 0},
  "extra_time": {"home": 0, "away": 0},
  "penalties": {"home": 4, "away": 3},
  "counted": true,
  "revision": {"version": 2, "dataset_version": 12, "observed_at": "2032-12-27T00:00:00Z",
               "published_at": "2026-12-24T00:10:59.911369Z"}
}
```

## Tests

The Stage 02 acceptance checklist in
[`development-progress.md`](../development-progress.md#stage-02-acceptance-checklist)
maps every criterion to the test that proves it.

- Guards are tested through raw SQL, asserting the SQLSTATE.
- `test_league_sizes_are_data` builds 24-, 22- and 20-club leagues.
- `test_every_version_is_reproducible` re-reads versions 1–6 after the last release, a
  derived points table included, and compares them with what was captured at the time.
- Concurrency tests use lock choreography through `pg_stat_activity` rather than sleeps.
  They cover gapless releases, one winner for two supersedes, disjoint outbox claims, and a
  licence review racing a publication.
- The 02.5a branch ran 656 tests locally, all passing, with 99% coverage; CI runs them on
  PostgreSQL 17.

## Trade-offs

- **One global publication lock.** Releases are serialized, which keeps versions gapless
  and simple. It may need partitioning per competition if ingestion contends.
- **A polymorphic `canonical_id`.** `external_mapping.canonical_id` has no foreign key; the
  service checks the canonical row exists. Separate per-type tables would have multiplied
  the lifecycle triggers.
- **Projection columns on `match`.** They duplicate data for fast lists, which is why a
  deferred trigger must check them.
- **No aggregates or away goals.** A two-legged tie's aggregate is a standings concern, so
  the schema stores each leg and leaves the aggregate to Stage 04.
- **No `source_refs` on the match resource yet.** Every revision already names its
  `source_record`, but the resource does not expose it until real records exist
  (Stage 03).

## What Stage 03 and 04 inherit

- **Stage 03 (ingestion).**
  - It publishes through `publish_release`.
  - It maps external ids through `external_mapping` and records observations in `source_record`.
  - It relays `data.changed` events from the outbox.
  - It starts on synthetic adapters; the licence decision comes before the first real import.
- **Stage 04 (standings).** It reads `stage_revisions_as_of` and `stage_adjustments_as_of`
  at a version and applies the ruleset's scoring and tie-breakers. A historical table
  becomes a pure function of `(stage, dataset_version)`.
