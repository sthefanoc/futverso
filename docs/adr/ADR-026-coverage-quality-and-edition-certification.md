# ADR-026: Coverage, quality checks and edition certification

- Status: Accepted. The seven decisions below were approved by the owner on 2026-12-24.
- Date: 2026-12-24

## Amended by 03.8a

[ADR-030](ADR-030-takedown-staged-purge-and-source-cli.md): the blocking reason `RESULTS_WITHHELD` counts the season's matches whose result a
source takedown withholds; they count as no score, so a certified season lapses.

## Amended by 03.8c

Decision D9 of [ADR-029](ADR-029-g1-licence-gate-and-first-sources.md) (the courtesy
attribution on source and coverage pages): each item of `data.sources` in
`GET /api/v1/seasons/{season_id}/coverage` gains `attribution` (nullable string), the
source's own credit, as `GET /api/v1/sources` and `source_refs` already show it. Only
display-approved sources are listed, so a source without display approval shows neither
itself nor its attribution. The attribution is read for the public response only: the
internal report, its checksum and `coverage show` are unchanged, so no certification
lapses because of it.

## Context

Stage 03 asks for a coverage report per edition: how many fixtures and scores a season
should have, how many it has, which sources they came from, and whether the edition can be
called complete. The 03-ingestion plan sketches a `source_coverage` table and a
`GET /seasons/{id}/coverage` endpoint. The data it needs already exists: the effective
ruleset's `scheduled_games_expected` (ADR-007, ADR-017), the stage members and rounds,
the current match revisions and the records they cite (ADR-008, ADR-024), the licence
state of each source (ADR-018) and the ingestion scopes with their issues (ADR-022 to
ADR-024).

## Decision

1. **Split 03.5** into 03.5a (coverage computed on read, quality checks, the
   `coverage show` command, coverage in `ingest report` and `ingest approve`) and 03.5b
   (certification, the public endpoints and the client). *(Approved by the owner, 2026-12-24.)*
2. **Computed on read.** A new `coverage` module computes the report from the catalog,
   matches, provenance and ingestion facades. It writes nothing. `source_coverage` is not
   created in 03.5a; it is written in 03.5b only as a snapshot at certification.
   *(Approved by the owner, 2026-12-24.)*
3. **Manual certification that lapses** (03.5b): `coverage certify` records who certified
   which data version and report checksum; a later data version makes it lapse;
   `coverage revoke` withdraws it. *(Approved by the owner, 2026-12-24.)*
4. **Three statuses.** `blocked` when any reason is blocking, otherwise `partial`;
   `complete` only for a certified edition (03.5b). `NOT_CERTIFIED` is always a reason
   until then, and `ready_for_certification` is true when it is the only one.
   *(Approved by the owner, 2026-12-24.)*
5. **Strict criteria, no waivers.** Every reason other than `NOT_CERTIFIED` prevents
   certification; there is no override flag. *(Approved by the owner, 2026-12-24.)*
6. **Multiplicity derived from E**, with no ruleset schema v2: a league or group stage is
   a round robin played `k = E / C(n, 2)` times (summed over groups); a knockout or
   playoff stage has E matches in ties of `legs`. *(Approved by the owner, 2026-12-24.)*
7. **Public exposure** (03.5b): only display-approved sources, with minimal fields
   (slug, counts, last publication). *(Approved by the owner, 2026-12-24.)*

### The checks

`modules/coverage/rules.py` is pure. For each stage, with E the effective ruleset's
`scheduled_games_expected` and n the members:

- League or group: fewer than two members in the stage or a group is
  `STAGE_WITHOUT_MEMBERS`; E null is `EXPECTED_UNKNOWN`; E zero or not a multiple of the
  pairs is `EXPECTED_NOT_ROUND_ROBIN`. Otherwise `k = E / pairs`. A league has
  `k (n - 1)` rounds for an even n and `k n` for an odd one (`ROUND_COUNT_MISMATCH`). A pair
  playing more than k times is `PAIR_OVERPLAYED`; for an even k, an ordered pair playing
  more than `k / 2` times is `HOME_AWAY_IMBALANCE`; a club twice in one round is
  `CLUB_TWICE_IN_ROUND`; a match without a round is `MATCH_WITHOUT_ROUND`; a group match
  between groups is `CROSS_GROUP_MATCH`.
- Knockout or playoff: E not a multiple of `legs` is `EXPECTED_MISMATCH`; a pair playing
  more than `legs` matches is `PAIR_OVERPLAYED`; a repeated `(pair, leg)` is
  `DUPLICATE_LEG`. Rounds are not counted (a tie may span rounds).
- Any stage: a match with a club that is not a member of the stage is
  `MATCH_WITH_NON_MEMBER`.
- One ruleset with E effective for several stages of the season: E cannot be split, so
  every such stage is `EXPECTED_AMBIGUOUS`.
- Fixtures (every match, any status) against E: `FIXTURES_EXCEED_EXPECTED` or
  `FIXTURES_INCOMPLETE`. Scores (finished or awarded, current revision counted) against
  E: `SCORES_INCOMPLETE`. An inactive participation among the members is
  `INACTIVE_PARTICIPANT`.

Season-wide: `STRUCTURE_ISSUE` (the 02.2 structure check), `SOURCE_NOT_APPROVED` (a cited
source not approved for storage and display), `OPEN_INGESTION_ERRORS` and
`QUARANTINED_RECORDS` (in the linked scopes) are blocking; `SEASON_NOT_COMPLETED`,
`SEASON_WITHOUT_STAGES`, `MATCH_WITHOUT_SOURCE` (current revision cites no record),
`REQUIRED_DATA_NOT_COLLECTED` (a tie-breaker needs cards, which are not collected yet) and
`UNPUBLISHED_RECORDS` (staged or reconciled, not approved) are incomplete. The blocking
codes come first in `ReasonCode`; reasons are ordered by severity, code, then stage slug.

A linked scope is `season:<ref>` for each confirmed season mapping that points at the
season (`competition/season`, unescaped by `unscope_key`, the inverse of `_scoped`).

### The report

`coverage.service.season_coverage(session, season_id)` returns the season, the data
version (the last release that changed a match or adjustment of the season), the status,
`ready_for_certification`, the reasons, the features (`fixtures` and `scores` with
`expected_count`, `observed_count` and `status`; `cards` and `player_stats` are
`not_collected`), the stages, the sources (slug, licence status, fixtures and scores
observed, last publication) and the ingestion health, plus `report_checksum`, the SHA-256
of the canonical JSON of the rest. An unknown season raises `NotFoundError`. It runs a
fixed number of statements: 9 without a linked scope, 11 with one, whatever the number of
matches; 03.5b adds one, the season's latest certification row (10 and 12).

### Boundaries

Coverage reads the other modules only through their `public` facades, and is the only
module allowed to import ingestion, through the new `ingestion/public.py` (AST tests). No
module imports coverage; the admin CLI does.

### Admin CLI

- `coverage show --season COMPETITION/LABEL`: read-only (rolled back), prints the report;
  `UNKNOWN_COMPETITION` and `UNKNOWN_SEASON` exit 1.
- `ingest report` adds `result.coverage[]`: a summary per season the source's confirmed
  season mappings for the scope point at (empty when none).
- `ingest approve` adds `seasons[*].coverage`, the same summary after the release. The CLI
  adds it; `publish.approve` is unchanged.

## Certification and the public API (03.5b)

Implemented in task 03.5b (migration `fe4cac80754b`).

### Tables

`season_certification` holds the certifications and revocations of a season in order
(`seq`, an identity): `action` (`certify` or `revoke`), the season's `data_version` when the
row was recorded, `report_checksum` (a `certify` row only), `note` and `actor`.
`source_coverage` snapshots, for a `certify` row, each cited source's licence status,
fixtures and scores observed and last publication. Both are append-only (guard triggers,
SQLSTATE 23000); a `source_coverage` row of a `revoke` row is refused.

### States

The latest row decides: no row is `none`; a `revoke` row is `revoked`; a `certify` row
is `certified` while its data version is the season's current one and the season is still
ready, otherwise `lapsed` (a new release of the season, or a new reason such as a licence
withdrawn). A certified season reads `complete` and drops `NOT_CERTIFIED` from its
reasons. `report_checksum` covers the computed report only, never the certification, so
certifying does not change it and the same pinned checksum certifies once.

### Commands

- `coverage certify --season C/L --expect-report CHECKSUM --note TEXT --actor HANDLE
  [--dry-run]`: in one transaction, under the season's advisory lock and then the
  publication lock (no release commits between the check and the row), recomputes the
  report. A checksum other than the one pinned is `REPORT_STALE` (409); a certified
  season records nothing (`already_certified`); a season with any reason other than
  `NOT_CERTIFIED` is `COVERAGE_NOT_CERTIFIABLE` (422, the reasons listed). Otherwise it
  records the `certify` row and one `source_coverage` row per source.
- `coverage revoke --season C/L --note TEXT --actor HANDLE [--dry-run]`: records a
  `revoke` row over the latest certification, lapsed or not; `NOT_CERTIFIED` (409) when
  the season has none or is revoked already.
- `coverage show` adds `certification` (state, action, data version, checksum, actor,
  note, time of the latest row); `ingest report` and `ingest approve` summaries add the
  state.

The checksum is required: a certification attests one report the actor read. A season
lapses on its own; nothing rewrites the rows. A concurrent licence review or ingestion
change is not serialized with the certification: it shows at the next read (lapsed).

### Public API

- `GET /api/v1/seasons/{season_id}/coverage`: `{data, meta {dataset_version,
  generated_at}}` from one `REPEATABLE READ` snapshot. `data` has the season, status,
  readiness, data version, reasons, features, stages, the display-approved sources
  (`licence_state` `approved` or `restricted`) and the certification state, data version
  and time. The report checksum, ingestion scopes and health, and the actor and note of a
  certification are never exposed. An unknown season is 404.
- `GET /api/v1/sources`: display-approved sources ordered by slug (ADR-016 keyset
  pagination, `limit` 1 to 100, default 25): id, slug, name, kind, homepage URL,
  attribution and `is_synthetic`; the licence review is never exposed.

The OpenAPI document and the TypeScript client are regenerated.

## Consequences

- No migration, no API change and no write path in 03.5a: the report always reflects the
  current data, and a licence change shows at the next read (the checksum changes, the
  data version does not).
- 03.5b adds the only write path: certification rows, never changed. A certification is
  evidence of one report at one data version, so any later change lapses it and a new
  certification is needed.
- E is the only schedule input; a regulation that is not a k-fold round robin (for example
  an uneven split schedule) reads as `EXPECTED_NOT_ROUND_ROBIN` until a ruleset v2 says
  more.
- Cards and player statistics are reported but never collected yet, so a ruleset whose
  tie-breakers need cards can never be ready for certification.
