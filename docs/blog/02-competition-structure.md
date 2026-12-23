---
title: "Modeling football competitions beyond a 38-round league: stages, groups and rounds"
slug: competition-structure
date: 2026-12-23
tags: [postgresql, sqlalchemy, alembic, data-modeling, football]
summary: "How Futverso models the structure inside a season (stages with per-stage rulesets, groups, participations that survive withdrawals, and ordered rounds) so that 24-, 22- and 20-club leagues and group-plus-knockout cups are just data, with composite foreign keys keeping every reference inside its own season and competition."
status: draft
---

# Modeling football competitions beyond a 38-round league: stages, groups and rounds

## Context

Task 02.1 gave Futverso its catalog: competitions, immutable versioned rulesets, seasons,
clubs and aliases, plus a read API. A season still had no inside. Task 02.2a adds that
inside: the stages a season is split into, the clubs registered in it, the clubs that play
in each stage or group, the ordered rounds of each stage, and venues. Matches (02.3) will
reference all of them.

Every example here is fictional: country `ZZ`, `.example` URLs and invented names.

## The problem

The easy model is "a season has 20 clubs and 38 rounds". The architecture forbids it
("jamais fixar 20 clubes/38 rodadas"), and with reason:

- the number of clubs changes between editions (a league of 24 plays 46 rounds, one of 22
  plays 42);
- cups mix a group stage, two-legged knockout ties and a one-leg final;
- a stage can follow different rules from the rest of its season;
- clubs withdraw or are excluded in the middle of a season, and their matches still exist.

On top of that, matches will point at a stage, a round and two participations. Nothing may
let a match of one season reference a club registration of another.

## Alternatives we weighed

**Groups: a stage per group, a `stage_group` table, or a code on the membership.**

| Option | Cost |
|---|---|
| One stage per group | "Best third-placed clubs across groups" becomes a computation across stages, and standings lose their single scope |
| A `stage_group` table | An extra entity and foreign key for what is, in every spec example, a label |
| `group_code` on `stage_membership` | The rule "group stages need a code, others take none" cannot be a simple database check |

We chose the third, which is also what the spec sketches
(`stage_membership(stage_id, participation_id, group_code?)`), and the owner approved it.
A group stage is one stage; standings rank it per group or combined, as the ruleset's
`group_handling` says.

**Ruleset per stage: NOT NULL or inherited.** Making every stage name a ruleset would
duplicate the season's rules on every ordinary stage. A nullable `stage.ruleset_id` where
NULL means "inherit the season's ruleset" keeps the common case empty and the exception
explicit.

**Consistency: triggers or composite foreign keys.** A trigger could check that a stage's
override belongs to the same competition, but it is code that must be kept in sync. A
composite foreign key says the same thing declaratively, if the child row carries the
columns to compare.

## Implementation

The stage carries a redundant `competition_id`, copied from its season by the service, so
two composite foreign keys can do the work:

```python
ForeignKeyConstraint(
    ["season_id", "competition_id"],
    ["season.id", "season.competition_id"],
    name="fk_stage_season_id_competition_id_season",
    ondelete="RESTRICT",
),
ForeignKeyConstraint(
    ["ruleset_id", "competition_id"],
    ["ruleset.id", "ruleset.competition_id"],
    name="fk_stage_ruleset_id_competition_id_ruleset",
    ondelete="RESTRICT",
),
```

Under PostgreSQL's default `MATCH SIMPLE`, a NULL `ruleset_id` skips the second check, so
"inherit" needs no special case. The first foreign key needs `UNIQUE (id, competition_id)`
on `season`, which the migration adds before creating `stage` and drops last on downgrade.

The same pattern ties a membership to one season. `stage_membership` carries `season_id`
and references both `stage(id, season_id)` and `participation(id, season_id)`. `round` and
`participation` get `UNIQUE (id, stage_id)` and `UNIQUE (id, season_id)` now, so matches
in 02.3 can use the same trick.

The naming convention only spells a foreign key's first column, so composite keys are
named explicitly. The longest, `fk_stage_membership_participation_id_season_id_participation`,
is 60 characters; a unit test keeps every name at 63 or fewer, PostgreSQL's limit.

Rounds have a `sequence` (order, unique in the stage) and an optional official `number`
(unique when set, so several unnumbered rounds are fine). A two-legged tie is one round;
its legs will be matches. Participations are never deleted: a club that leaves gets
`status = 'withdrawn'` or `'excluded'` and an optional `left_on` date, and a check
constraint forbids `left_on` while the club is still active.

**Advancement targets are checked later, not on write.** A ruleset says, for example,
"positions 1 to 2 of each group go to `quartas-de-final`". Rulesets belong to a
competition and are shared by its seasons, and the target stage is usually created after
the group stage, so a write-time constraint would get in the way. Instead,
`check_season_structure` runs a pure function over the season's stages and their
effective rulesets and reports five kinds of issue: unknown target, target that does not
come later, group stage without group handling, knockout stage without knockout rules, and
an advancement position beyond the members of the stage or of its smallest group. A stage
with no members yet (before its draw) is incomplete rather than inconsistent, so positions
are only checked once it has members.

## Tests and results

All results below are from local runs on PostgreSQL 17.12 (a throwaway container) on
2026-12-23; the CI run is recorded in the pull request and the progress document.

- **Leagues of 24, 22 and 20 clubs**, one parametrized test. The round count is computed
  from the club count by a test helper (`2 * (clubs - 1)`), never typed in: the database
  ended with 46, 42 and 38 rounds and 24, 22 and 20 members, and the structure check was
  clean for each.
- **A fictional cup**: 16 clubs in groups A to D with a per-group ruleset, two-legged
  quarter-finals and a one-leg final, each with its own override. Zero structure issues;
  the member count per group read back as 4, 4, 4, 4. Adding a one-club group E made the
  check report `ADVANCEMENT_BEYOND_MEMBERS`.
- **Raw SQL**, without application code: a stage override from another competition fails
  on `fk_stage_ruleset_id_competition_id_ruleset`; a membership joining a stage of one
  season with a participation of another fails on
  `fk_stage_membership_participation_id_season_id_participation`; deleting a participation
  that has members fails.
- **Every unique and foreign-key constraint maps to a domain error** with fixed text, or
  is a superset of a primary key that cannot be violated. A unit test enforces this, so a
  new constraint cannot silently surface as an unmapped database error.
- **The migration** upgrades, passes `alembic check` with no operations, downgrades to the
  catalog revision leaving exactly the five catalog tables, and upgrades again.
- `grep -rnE '\b(38|20)\b' apps/api/src/futverso/modules` finds nothing.

The full suite: 315 tests passed, none skipped, 98.21% coverage locally and 98.39% in CI
(all ten jobs green, run 51368582400). The new `structure.py` is at 100%.

## Trade-offs

- The group-code rule lives in the service. Another writer, such as a future ingestion
  job, must go through the same service or repeat the check.
- The structure check must be run; nothing forces it yet. The admin CLI wires it in 02.5.
- Redundant `season_id` and `competition_id` columns must be copied correctly; the
  composite foreign keys reject a wrong copy, but they are still columns to maintain.
- Whether a withdrawn club's results count is left to a future ruleset version: the model
  only keeps the facts.

## Next steps

02.2b exposes `GET /seasons/{id}/stages` and `GET /stages/{id}/rounds` on the existing
pagination contract. 02.3 adds matches, which will lean on every composite key created
here.
