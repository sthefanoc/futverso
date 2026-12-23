# ADR-017: Competition structure: stages, groups, participations and rounds

- Status: Accepted
- Date: 2026-12-23

## Context

A season is more than a list of clubs and 38 rounds. Real formats mix a league phase, a
group stage, knockout ties with one or two legs, and playoffs. The number of clubs
changes between editions, clubs withdraw or are excluded, and a stage may follow
different rules from the rest of the season. [00-architecture.md §2](../00-architecture.md)
(ADR-007) forbids assuming a fixed format ("jamais fixar 20 clubes/38 rodadas"), and
[02-domain.md](../02-domain.md) lists `stage`, `participation`,
`stage_membership(stage_id, participation_id, group_code?)`, `round` and `venue`.

Standings (Stage 04) are computed per stage, and matches (02.3) reference a stage, a
round, two participations and a venue. Those references must be consistent: a match of
one season can never point at a participation of another season.

## Decision

- **Module.** The structure lives in `modules/catalog`. Architecture §3 lists
  "fase, rodada, participantes" under the catalog. A separate module would split one
  aggregate (season → stage → round) and force cross-module repository imports.
- **Stage.** A stage belongs to one season, with a `type` (`league`, `group`,
  `knockout`, `playoff`), a `sequence` unique in the season, and a slug unique in the
  season. Stage slugs are curated and stable, like every slug (ADR-006).
- **Ruleset per stage.** `stage.ruleset_id` is nullable:
  - NULL means the stage inherits the season's ruleset;
  - a non-NULL override must belong to the same competition.

  The stage carries a redundant `competition_id`, copied from the season by the service.
  Two composite foreign keys enforce consistency in PostgreSQL:
  - `(season_id, competition_id) → season(id, competition_id)`;
  - `(ruleset_id, competition_id) → ruleset(id, competition_id)`.

  Under `MATCH SIMPLE` a NULL `ruleset_id` skips the second check, which is exactly
  "inherit". `season` gains `UNIQUE (id, competition_id)` as the target.
- **Groups are a `group_code` on the membership.** **Owner-approved (2026-12-23).**
  - A group stage is one stage, and each member carries a `group_code` (`A`, `B`, …).
  - There is no `stage_group` table and no parent and child stages.
  - This keeps one standings scope per stage. It also makes `group_handling.scope =
    combined` (for example, ranking the best third-placed clubs across groups) a
    computation inside one stage, not across stages.
  - `group_code` is required on members of `group` stages and forbidden on every other
    type. This rule is checked by the service, not the database: a database rule would
    need the stage type copied into the membership row and a third column in the
    composite key.
- **Participation and membership.**
  - A participation is a club registered in one season, unique per (season, club).
  - A membership is a participation in one stage, unique per (stage, participation).
  - The membership carries a redundant `season_id`, so two composite foreign keys
    guarantee that the stage and the participation belong to the same season:
    - `(stage_id, season_id) → stage(id, season_id)`;
    - `(participation_id, season_id) → participation(id, season_id)`.
  - `stage(id, season_id)` and `participation(id, season_id)` are unique so that matches
    (02.3) can use the same pattern.
- **Withdrawn and excluded clubs.** **Owner-approved (2026-12-23).**
  - Participations are never deleted: foreign keys are `RESTRICT` and no delete service
    exists.
  - A club that leaves gets `status` `withdrawn` or `excluded` and an optional `left_on`
    date. `left_on` is only allowed when the status is not `active`.
  - Its memberships stay, because its matches still exist.
  - Whether its results count is a regulation matter, deferred to ruleset v2 and Stage 04.
- **Rounds.** A round belongs to one stage, with a `sequence` (order, unique in the
  stage), an optional official `number` (unique in the stage when set; several
  unnumbered rounds are allowed), a label and optional dates. There is no upper bound on
  the number of rounds. A two-legged knockout tie is one round; its legs are matches
  (02.3). `round(id, stage_id)` is unique for the match foreign key.
- **Venues.** **Owner-approved (2026-12-23).** A venue has a curated slug (ADR-006), a
  name that is not unique, an optional city and state, and a country. There is no
  capacity, which changes over time and nothing uses yet. There is no club home venue,
  which is per season at best and will belong to the participation if needed.
- **Advancement targets are a deferred check.** `advancement_rules.target_stage_slug`
  (ADR-007) is resolved by `check_season_structure`, a read-only service over the pure
  `structure.check_structure`. It reports:
  - unknown targets;
  - targets that do not come after their source;
  - group stages without `group_handling`;
  - knockout or playoff stages without `knockout` rules;
  - advancement positions beyond the members of the stage or of its smallest group
    (per-group ranking). A stage without members is not populated yet (for example
    before a draw), so its positions are only checked once it has members.

  It is not a write constraint, because rulesets are competition-scoped and shared by
  seasons, and a target stage is usually created after its source. The admin CLI (02.5)
  runs it as `validate-rules`.

## Consequences

- No club, stage, group or round count is a constant in code. A league of 24, 22 or 20
  clubs, or a group stage followed by knockouts, is data; the tests prove each case.
- Cross-season and cross-competition references are impossible at the database level,
  whatever client writes.
- The redundant `season_id` and `competition_id` columns cost a few bytes per row and must
  be copied by the services. The composite foreign keys reject a wrong copy.
- The group-code rule and the advancement targets depend on the services and on running
  the structure check. Both are recorded in the debt list of
  [development-progress.md](../development-progress.md).
- The groups decision shapes Stage 04: standings rank a stage, either per group or
  combined, as `group_handling` says.

## References

- [00-architecture.md §2–§4](../00-architecture.md)
- [02-domain.md](../02-domain.md)
- [04-standings.md](../04-standings.md)
- [ADR-006](ADR-006-own-ids-and-source-adapters.md), [ADR-007](ADR-007-versioned-immutable-rulesets.md)
- [docs/data-model.md](../data-model.md)
