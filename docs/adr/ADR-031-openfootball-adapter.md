# ADR-031: openfootball adapter

- Status: **Accepted**. The owner approved the 03.8 decisions N1–N12, with their recommended
  defaults, on 2026-12-25 (recorded in [ADR-030](ADR-030-takedown-staged-purge-and-source-cli.md)
  and in `development-progress.md`); N7–N12 are implemented here.
- Date: 2026-12-25
- Scope: task 03.8b. Amends ADR-021, ADR-022, ADR-027 and ADR-028 D3.

## Context

[ADR-029](ADR-029-g1-licence-gate-and-first-sources.md) approved openfootball
`football.json` (CC0 1.0) as the first real source: league match files only, pinned to a
commit, at most one request per file per day, an informative User-Agent, and player fields
dropped before storage. 03.8a (ADR-030) shipped the purge and takedown it required first.
Until now two rules kept every real source out: `ensure_ingestible` and
`publish._check_source` refused any non-synthetic source (ADR-022), and `INGEST_HTTP_*`
accepts `.example` hosts only (ADR-028 D3).

## Decision

### Where a real source may be fetched

- `modules/ingestion/providers.py` holds `REAL_SOURCES`, one entry per real source, in code:

  | Slug | Host | Path prefix | Interval |
  |---|---|---|---|
  | `openfootball-football-json` | `raw.githubusercontent.com` | `/openfootball/football.json/` | 24 h |

- `INGEST_HTTP_*` is unchanged and still `.example` only: a setting can never point the
  fictional feed's harness at a real host.
- `pinned_policy(settings, slug, pin, seasons=n)` builds the fetcher's policy:

  | Field | Value |
  |---|---|
  | `base_url` | `https://raw.githubusercontent.com/openfootball/football.json/<pin>/` |
  | `allowed_hosts` / `allowed_path_prefix` | that host / `/openfootball/football.json/<pin>/` |
  | scheme | https, whatever `APP_ENV` |
  | `max_attempts` / `max_requests` | 1 / the number of seasons planned (1–4) |
  | `min_interval_s`, timeout, deadline | 1 s, 15 s, 45 s |
  | `max_response_bytes` | 2 MiB |
  | `accepted_media_types` | `application/json`, `text/plain` (the raw host answers `text/plain; charset=utf-8`; the body is still parsed as strict JSON) |
  | `user_agent` | `futverso-ingestion/<GIT_COMMIT_SHA or dev> (+https://github.com/sthefanoc/futverso)` (N11) |
  | API key | none |

- The harness checks host, scheme, port and path prefix (dot segments included) **before
  any send**, and never follows a redirect. `HttpPolicy` gains `allowed_path_prefix`,
  `accepted_media_types` (default JSON only) and `user_agent` (default unchanged), so the
  fictional feed behaves as before.
- The pin must match `^[0-9a-f]{40}$`: the CLI argument, `pinned_policy` and the provider
  each check it.

### The provider (`modules/ingestion/openfootball.py`)

- Registry `OPENFOOTBALL`: `br.1` → Brasileiro Série A, `America/Sao_Paulo`, seasons
  `("2025",)` (D4). `list_competitions` and `list_seasons` read it and send no request.
- A season reference is `<season>/<code>` (`2025/br.1`, plan finding 12), which is also
  the file path, so scopes of two competitions never collide. A reference outside the
  registry raises `SEASON_NOT_OFFERED` before any request.
- `fetch_matches`: no cursor (`INVALID_CURSOR`), one GET, the body must be an object whose
  `matches` is a list of at most 500 items (else `INVALID_SCHEMA`), one page.
- **Allow-list projection, first:** each item keeps `round`, `date`, `time`, `team1`,
  `team2` and `score`; `score` keeps `ft`, `ht`, `et` and `p`, each a pair of non-negative
  integers, and a bare list is `ft`. Every other key (`goals1`, `goals2`, `ground`, any
  unknown key) is dropped before anything reads it.
- The stored raw payload always has exactly the keys `round`, `date`, `time`, `team1`,
  `team2`, `score_ft`, `score_ht`, `score_et`, `score_p` (strings like `"2-1"`, or null).
  `reference_uri` is the pinned file URL, so every record names its commit.
- DTO mapping:

  | DTO field | Value |
  |---|---|
  | `external_id` | `<season ref>:<team1>~<team2>` (stable if the match moves; ≤200 characters) |
  | `competition_ref` / `season_ref` | the code / the season reference |
  | `stage_ref` | `league` (a league file is one stage) |
  | `round_ref` | `round`, trimmed |
  | `home_ref` / `away_ref` | `team1` / `team2`, trimmed |
  | `status`, `regular` | `finished` and `ft` with a full-time score, else `scheduled` |
  | `extra_time` | `et − ft`: upstream `et` is the score after extra time, while ADR-008 stores extra-time goals only (an `et` below `ft` is refused) |
  | `penalties` | `p` when present |
  | kickoff | date and time: `exact`, the local time in the registry zone converted to UTC (N10); a time in a DST gap is refused, an ambiguous one takes its first instant; date only: `date_only`; neither: `unknown` |

  `ht` stays in the raw payload only (the raw `score_et` keeps the upstream cumulative
  value). A score without `ft`, a time without a date, a bad date, time or pair, a non-string text or a non-object item becomes a rejected row with
  locations and types only. A pair repeated in one file takes the existing
  `CONFLICTING_DUPLICATE` path.

### The guard (amends ADR-022)

Every provider declares `synthetic` (CSV and fictional: `true`; openfootball: `false`).
`ensure_ingestible(session, source_id, *, provider)` checks, in order:

1. the source exists (`UNKNOWN_REFERENCE`);
2. the provider's slug is the source's (`PROVIDER_SOURCE_MISMATCH`);
3. a non-synthetic source is in `REAL_SOURCES` (`SOURCE_NOT_ENABLED`);
4. the provider's kind equals the source's `is_synthetic` (`PROVIDER_SOURCE_MISMATCH`):
   the CSV and fictional providers keep refusing real sources, and the openfootball
   provider refuses a synthetic one;
5. the source is approved with storage (`SOURCE_USAGE_NOT_PERMITTED`).

`publish._check_source` keeps rule 3 only; `publish_release` already requires an approved
source with storage and display (ADR-018). In 03.8 nothing real is published (N1): every
openfootball record stays quarantined until 03.9 maps the real catalog.

### Daily limit and dry run

- `service.ensure_fetch_allowed` runs inside the scope lock, before the run opens, for any
  source with a `REAL_SOURCES` interval: if any `ingestion_run` of the scope started in the
  last 24 h, failed runs included, it raises `FETCH_TOO_SOON` (409, exit 1) and nothing is
  written or sent (N8). It reads `ix_ingestion_run_source_id_started_at`; no migration.
- `ingest backfill --dry-run` is refused for a real source (`DRY_RUN_FETCH_REFUSED`, N9):
  the request would go out while the rolled-back run would leave no trace for the daily
  check. Preview with a real sync, which never publishes, then `ingest approve --dry-run`.

### CLI (amends ADR-021)

`ingest backfill --source openfootball-football-json --http --pin SHA40
(--season-ref 2025/br.1 | --competition-ref br.1) --actor H [--resume] [--limit N]`.
Before any connection: a missing or malformed `--pin` is a usage error (exit 2);
`--file` gives `FILE_NOT_ALLOWED`, `--dry-run` gives `DRY_RUN_FETCH_REFUSED`, a season
outside the registry gives `SEASON_NOT_OFFERED`, and `--pin` on another source gives
`PIN_NOT_APPLICABLE`. The result (and a refusal) echoes `pin` and `requests`; error texts
never contain the pin, a URL or a response.

## Amendments

- **ADR-022:** the synthetic-only guard becomes the kind match above plus the
  `REAL_SOURCES` registry; `ensure_ingestible` takes the provider.
- **ADR-028 D3:** `INGEST_HTTP_*` stays `.example` only. A host in `REAL_SOURCES` is hard-coded
  for one approved real source, with a pinned path prefix. Media types and User-Agent are
  per policy. D6 (no cross-process quota) is partly resolved by the per-scope daily check;
  D7 (no ETag) is not needed while the URL is pinned to a commit.
- **ADR-021:** `ingest backfill` gains `--pin`.
- **ADR-027:** the worker stays synthetic. Its CSV provider is synthetic, so the kind
  match refuses a real source there (`PROVIDER_SOURCE_MISMATCH`, dead-lettered).

## Consequences

- One real host is reachable, by one command, for one approved source, at one commit.
- `tzdata` is a runtime dependency, so the slim image resolves `America/Sao_Paulo`.
- A renamed team upstream changes `external_id`: the record is quarantined, not merged.
- Upstream shape drift (for example `rounds[]` in older files) fails closed with
  `INVALID_SCHEMA`.
- The `text/plain` media type was confirmed by the one excerpt capture (N12); the policy
  also accepts `application/json`.

## Alternatives considered

- **Reuse `INGEST_HTTP_*` for openfootball:** one global setting for the fictional feed and
  a real host, and any host would be one environment variable away. Rejected.
- **An ETag cache instead of a pin:** it would still fetch moving data; a pin fixes it.
- **Allow `--dry-run` with a live fetch:** it cannot honour the daily limit. Rejected.

## References

- [ADR-018](ADR-018-source-provenance-and-licence-gate.md),
  [ADR-021](ADR-021-admin-cli-and-demo-seed.md),
  [ADR-022](ADR-022-ingestion-contract-runs-and-staging.md),
  [ADR-027](ADR-027-scheduled-ingestion-jobs.md),
  [ADR-028](ADR-028-http-provider-harness-and-backfill.md),
  [ADR-029](ADR-029-g1-licence-gate-and-first-sources.md),
  [ADR-030](ADR-030-takedown-staged-purge-and-source-cli.md)
- Fixtures and their provenance: `apps/api/tests/fixtures/ingestion/openfootball/PROVENANCE.md`
