# ADR-030: Source takedown, staged-payload purge and the source CLI

- Status: **Accepted**. The owner approved the 03.8 decisions N1–N12 below, with their
  recommended defaults, on 2026-12-25.
- Date: 2026-12-25
- Scope: task 03.8a, the three prerequisites [ADR-029](ADR-029-g1-licence-gate-and-first-sources.md)
  sets before the first real record is stored. Amends ADR-018, ADR-021, ADR-025 and ADR-026.

## Context

ADR-029 lets openfootball `football.json` (CC0 1.0) be ingested once three things exist:

1. a purge of the staged copies (`staging_record.normalized_payload`), because ADR-018's
   `purge_payloads` covers only `source_record`;
2. a takedown that hides a source's results from every public read, without deleting a
   revision or a release (ADR-008 keeps them immutable);
3. admin commands that register, review, purge and take down a source, so the ADR-029
   takedown procedure is a list of commands, not SQL.

## Decision

### Staged-payload purge

- `staging_record.normalized_payload_purged_at` (timestamptz). Two CHECKs: a purged record
  has no payload (`ck_staging_record_purged_has_no_payload`) and every record has a payload
  or a purge time (`ck_staging_record_payload_or_purged`).
- The guard `ingestion_staging_record_guard` keeps the 03.4a state rules and allows one more
  change: the payload becomes NULL and the purge time is set, once, with nothing else in
  the same update. The checksum never changes.
- `ingestion.purge.purge_staged_payloads(source_id, staged_before)` is one `UPDATE … RETURNING`
  under a share lock of the source, whatever its licence status.
- Reconciliation and approval skip a purged latest record (`skipped_purged`,
  `skipped.purged`); no verdict or issue is written. A sync that observes the same data
  again stages a new record, which reconciles normally.

### Takedown

- `source_takedown` (provenance, append-only: a trigger refuses `UPDATE` and `DELETE` with
  SQLSTATE 23000): `source_id`, `season_id` (NULL means the whole source; no foreign key, so
  `provenance.models` stays a leaf, and the service checks the season through
  `catalog.public`), `action` (`withhold` or `reinstate`), `reason` (at most 500
  characters), `actor`, `effective_at`, and a `seq` identity for a stable order.
- `reason` summarises the request. It never holds the requester's name or contact details:
  those stay outside Futverso.
- The latest row in effect (`effective_at <= now`, then `seq`) of each (source, season)
  wins. A source's results for a season are withheld when that row is a `withhold`, for the
  whole source or for the season. A `reinstate` needs a `withhold` as the latest row of the
  same scope (`TAKEDOWN_NOT_ACTIVE` otherwise); lifting a season does not lift a whole-source
  withhold. A row may not take effect before the latest row of its scope (it would never
  apply), and the reason has no control characters.
- `provenance.service.record_takedown` locks the source `FOR UPDATE` (as a review does, so a
  publication in flight finishes first), appends the row and enqueues a `data.changed`
  outbox event (`aggregate_type = "source"`, no dataset version).

### Reads

- A match is **withdrawn** when its current revision's source record belongs to a source
  that withholds the match's season.
- `Match.result_state` is `available` or `withdrawn`. When withdrawn, `status`, `score`,
  `extra_time` and `penalties` are null and `counted` is false; the fixture (clubs, kickoff,
  round, venue) stays. `status` is therefore nullable.
- A `status` filter never matches a withdrawn match (`NOT EXISTS` on the withhold, added
  only when the filter is set).
- `source_refs` omits every reference of a source that withholds the match's season, also
  on matches whose current revision comes from another source.
- Coverage adds the blocking reason `RESULTS_WITHHELD` (with a count) and does not count a
  withdrawn match as a score. A certified season therefore reads `lapsed`.
- Standings (Stage 04) must apply the same rule; this is a debt row.

### CLI

`python -m futverso.cli.admin source …`, with the usual JSON output, audit line, exit codes
and `--dry-run`:

| Command | Effect |
|---|---|
| `register --slug --name --kind [--homepage-url] [--terms-url] [--attribution] [--raw-retention-days]` | A non-synthetic `pending` source with every use off. |
| `review --source --status [--uses all\|storage,display,…] [--terms-url] [--attribution] [--raw-retention-days] --note --reviewed-on` | A licence review; the actor is the reviewer. The note is not echoed. |
| `purge --source --before ISO [--raw] [--staged]` | Raw and/or staged purge; neither flag means both. Prints the counts. |
| `takedown` / `reinstate --source [--season C/L] --reason [--effective-at ISO]` | Appends a row. |
| `show --source` | Read-only: the review fields (the licence note included: an internal CLI) and the withholds in effect. |

### Takedown runbook (ADR-029 steps)

1. Record the request outside Futverso (who asked, when); keep only a summary for `--reason`.
2. `source review --source S --status rejected --note … --reviewed-on D --actor A`: every
   use off; ingestion and publication of the source stop.
3. `source purge --source S --before NOW --raw --staged --actor A`: no payload of the source
   remains; checksums stay.
4. `source takedown --source S [--season C/L] --reason … --actor A`: results withdrawn from
   the match API and coverage; `GET /sources` already omits the rejected source.
5. Check: `source show --source S` lists the withhold; `GET /api/v1/matches` shows
   `withdrawn`; `coverage show` lists `RESULTS_WITHHELD`.
6. Revisions and releases stay (audit trail). Lifting it is `source reinstate`, after a new
   approving review.

## 03.8 decisions (approved by the owner on 2026-12-25)

| # | Decision | Default approved | Part |
|---|---|---|---|
| N1 | Publication of Série A 2025 in 03.8 | No: 03.8 stops at sync and reconcile; the real catalog and publication move to 03.9 | c |
| N2 | Takedown scope | The whole source, or one season (`--season`) | a |
| N3 | Lifting a takedown | Append-only `withhold`/`reinstate` rows; the latest row per scope wins | a |
| N4 | API shape | `result_state`; nullable `status`; null results; `source_refs` filtered; excluded from `status` filters | a |
| N5 | Coverage | Blocking `RESULTS_WITHHELD`; certification lapses | a |
| N6 | CLI registration | Non-synthetic `pending` sources only; synthetic sources stay seed-only | a |
| N7 | Commit pin | A required `--pin SHA40` on `ingest backfill` for pinned providers | b |
| N8 | Daily limit | Persistent check, `FETCH_TOO_SOON` within 24 h; `max_attempts = 1` | b |
| N9 | `--dry-run` with a live real source | Refused (`DRY_RUN_FETCH_REFUSED`) | b |
| N10 | Time zone | IANA zone per competition code; `tzdata` runtime dependency | b |
| N11 | User-Agent | `futverso-ingestion/<sha or dev> (+https://github.com/sthefanoc/futverso)` | b |
| N12 | Fixture origin | A minimal real excerpt plus a hand-made fixture; fallback: hand-made only | b |

`source_takedown.season_id` has no foreign key (recommended in the plan).

## Consequences

- Nothing is deleted: a takedown is reversible and auditable; `match_revision` and
  `dataset_release` keep their rows.
- Public reads cost one more batched statement per page; a `status` filter adds one
  `NOT EXISTS` on a table with a handful of rows.
- The migration is reversible but lossy: the downgrade drops the takedown rows and the
  purge times (purged records keep a NULL payload); upgrading again marks records without a
  payload as purged.
- `status` is nullable in the OpenAPI contract and the generated client; the web app does
  not render matches yet.

## Alternatives considered

- **Deleting revisions or releases:** breaks ADR-008 immutability and reproducible versions.
- **Hiding withdrawn matches entirely:** the fixture is not the withheld data, and a hidden
  match would make coverage and standings disagree silently.
- **A boolean flag on `source`:** loses the history and the season scope.
- **A foreign key from `season_id` to `season`:** would make `provenance.models` import the
  catalog models, breaking the leaf rule.
