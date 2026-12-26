# Runbook: the first openfootball run (`2025/br.1`)

The procedure of the first manual fetch of a real source: one request for
`2025/br.1.json` of [openfootball `football.json`](https://github.com/openfootball/football.json)
(CC0 1.0), staged and reconciled, never published (decision N1). It follows
[ADR-029](../adr/ADR-029-g1-licence-gate-and-first-sources.md) (the source row and the
takedown procedure), [ADR-030](../adr/ADR-030-takedown-staged-purge-and-source-cli.md) (the
`source` commands) and [ADR-031](../adr/ADR-031-openfootball-adapter.md) (the provider, the
pin, the daily limit). Where and by whom it runs, and what happens to its database, are the
decisions N13 and N14 recorded in ADR-031.

**Rules for the whole run**

- One request to `raw.githubusercontent.com`, made by `ingest backfill`. No other command
  of this runbook contacts a real host; CI never does.
- **Any error code below: stop. Do not retry within 24 h.** A failed real run counts for
  the daily limit, so it also blocks `ingest backfill --resume` of that scope for 24 h
  (`FETCH_TOO_SOON`).
- Run on a throwaway Compose project (N13), never on a shared database. Record the
  evidence, then delete the project's volumes (N14).
- Never paste a payload into an issue, a PR or the progress document: counts, codes and
  checksums only.

## 1. Preconditions

- 03.8a (#62), 03.8b (#64) and 03.8c are merged into `staging`; the checkout is at
  `staging` HEAD with a clean tree.
- Docker with Compose v2, `jq`, and no other stack on the ports below.
- Direct HTTPS to `raw.githubusercontent.com`, with no TLS interception. The harness
  verifies against certifi only and ignores proxy and CA variables (ADR-028), so behind an
  intercepting proxy (a corporate proxy, an agent sandbox) the request fails with
  `SOURCE_UNAVAILABLE` and the scope is blocked for 24 h. A check made with `curl` does not prove
  this, because `curl` honours `CURL_CA_BUNDLE` and the system store. Attempt 1 failed this way
  (2026-12-26).
- `APP_ENV=local` (the Compose default). No `INGEST_HTTP_*` is needed: the real source's
  host and path prefix are fixed in code (`REAL_SOURCES`), never in settings.

```bash
git switch staging && git pull --ff-only && git status --short   # expect no output
export GIT_COMMIT_SHA="$(git rev-parse HEAD)"                     # names the User-Agent
export POSTGRES_PORT=55432 REDIS_PORT=56379 API_PORT=58000 WEB_PORT=53000
export RUN_JSON="$(mktemp)"                                       # outside the checkout
dc() { docker compose -p futverso-openfootball-run -f compose.yaml "$@"; }  # not the dev project
admin() { dc exec -T api python -m futverso.cli.admin "$@"; }
sql() { dc exec -T postgres psql -U futverso -d futverso -v ON_ERROR_STOP=1 -tAc "$1"; }
dc build && dc up --detach --wait --wait-timeout 180
curl -fsS "http://127.0.0.1:${API_PORT}/api/v1/version" | jq -r .commit  # = GIT_COMMIT_SHA
```

## 2. The pin

The documented pin is the commit the licence review (ADR-029) and the test excerpt
(`apps/api/tests/fixtures/ingestion/openfootball/PROVENANCE.md`) were taken at:

```bash
export PIN=d2e7f3a19cc33c927bc094a6206e6251475cfa20
```

A newer commit needs a new licence check first. Resolving one is a manual request to
`github.com` (`git ls-remote https://github.com/openfootball/football.json HEAD`), outside
this runbook. Record the pin used in the evidence table.

## 3. Register and review the source

The exact ADR-029 row. Replace `HANDLE` with the owner's handle (lowercase, e.g.
`owner:alice`).

```bash
export ACTOR="owner:HANDLE" SLUG=openfootball-football-json
admin source register --slug "$SLUG" --name "openfootball football.json" --kind dataset \
  --homepage-url https://github.com/openfootball/football.json \
  --terms-url https://github.com/openfootball/football.json/blob/master/LICENSE.md \
  --attribution "Match data: openfootball football.json, public domain (CC0 1.0)" \
  --raw-retention-days 365 --actor "$ACTOR" | jq -c '.result | [.licence_status, .uses]'
# ["pending",[]]
admin source review --source "$SLUG" --status approved --uses all --reviewed-on 2026-12-25 \
  --note 'CC0 1.0 Universal (LICENSE.md; README: "dedicated to the public domain"), reviewed at commit d2e7f3a. CC0 4(a) and 4(c): no trademark waiver, third-party rights not cleared. Upstream sources of the Football.TXT data are not documented. Club and competition names are identifiers only, no crests. League match files only; player fields (goals1, goals2) are never stored.' \
  --actor "$ACTOR" | jq -c '.result | [.licence_status, (.uses | length)]'
# ["approved",6]
```

`--reviewed-on` is the owner's approval date (ADR-029). The note is 369 characters; the
CLI accepts at most 500.

## 4. Fetch (the only request)

```bash
admin ingest backfill --source "$SLUG" --http --pin "$PIN" --season-ref 2025/br.1 \
  --actor "$ACTOR" > "$RUN_JSON"; echo "exit $?"
jq -c '.result | [.provider, .requests, .complete, (.seasons[0] | .action, .run.status,
  .run.records_seen, .run.records_staged, .run.records_rejected,
  .reconciliation.outcomes.unresolved)]' "$RUN_JSON"
# expected: ["openfootball",1,true,"synced","succeeded",380,380,0,380]
```

If the run succeeds with other counts (for example rejected records, or `invalid_key`
refs because a real round label or club name breaks a key rule), do not run it again:
record the counts as they are, with the rejected locations and types from `ingest report`
(never the values), and open a follow-up before 03.9. An error code stops the run (see the
table below).

There is no `--dry-run` for a real source (`DRY_RUN_FETCH_REFUSED`, N9): the request would
go out while the rolled-back run would leave nothing for the daily limit. `$RUN_JSON` holds
counts and identifiers only; it is deleted in step 8.

## 5. Verify

```bash
admin ingest report --source "$SLUG" --season-ref 2025/br.1 \
  | jq -c '[.result.issues.unmapped_keys | group_by(.entity)[] | {(.[0].entity): length}] | add'
# expected: {"club":20,"round":38,"season":1,"stage":1}
SRC="(select id from source where slug = '$SLUG')"
sql "select count(*) from source_record where source_id = $SRC"                   # 380
sql "select count(*) from source_record where source_id = $SRC
     and (payload ? 'goals1' or payload ? 'goals2')"                              # 0
sql "select count(*) from source_record where source_id = $SRC
     and reference_uri not like '%/football.json/$PIN/2025/br.1.json'"            # 0
sql "select count(*) from staging_record where source_id = $SRC"                  # 380
sql "select md5(string_agg(checksum, ',' order by external_id, checksum))
     from source_record where source_id = $SRC"                                   # record it
dc exec -T api python -c 'from futverso.core.config import Settings
from futverso.modules.ingestion.providers import OPENFOOTBALL_SLUG, pinned_policy
p = pinned_policy(Settings(), OPENFOOTBALL_SLUG, "'"$PIN"'", seasons=1)
print(p.user_agent, sorted(p.accepted_media_types), p.max_attempts, p.max_requests)'
# futverso-ingestion/<GIT_COMMIT_SHA> (+https://github.com/sthefanoc/futverso)
#   ['application/json', 'text/plain'] 1 1
```

The User-Agent and the accepted media types come from the code (ADR-031), not from a
capture. Nothing is published: `GET /api/v1/matches` keeps the same `dataset_version`,
and `GET /api/v1/sources` now lists the source with its attribution.

## 6. The daily limit

```bash
admin ingest backfill --source "$SLUG" --http --pin "$PIN" --season-ref 2025/br.1 \
  --actor "$ACTOR" | jq -c '[.error.code, .requests]'
# ["FETCH_TOO_SOON",0]   (exit 1; nothing sent, no run written)
```

## 7. Takedown drill (same throwaway database)

The ADR-029 procedure, steps 2 to 7, on the run's own data:

```bash
admin source review --source "$SLUG" --status rejected --reviewed-on "$(date -u +%F)" \
  --note "Takedown drill of the first run" --actor "$ACTOR" | jq -c '.result.uses'   # []
admin source purge --source "$SLUG" --raw --staged \
  --before "$(date -u +%Y-%m-%dT%H:%M:%S+00:00)" --actor "$ACTOR" \
  | jq -c '.result | [.raw_purged, .staged_purged]'                                 # [380,380]
admin source takedown --source "$SLUG" --reason "Takedown drill" --actor "$ACTOR" \
  | jq -c '.result.action'                                                         # "withhold"
sql "select count(*) from source_record where source_id = $SRC and payload is not null"  # 0
sql "select count(*) from staging_record where source_id = $SRC
     and normalized_payload is not null"                                           # 0
curl -fsS "http://127.0.0.1:${API_PORT}/api/v1/sources" | jq -r '[.items[].slug] | index("'"$SLUG"'")'  # null
admin ingest backfill --source "$SLUG" --http --pin "$PIN" --season-ref 2025/br.1 \
  --actor "$ACTOR" | jq -r .error.code                    # SOURCE_USAGE_NOT_PERMITTED, no request
```

## 8. Record, then discard (N14)

Fill the evidence table of `docs/development-progress.md` (03.8c) with: who ran it and
when, the pin, the `staging` commit, the counts of steps 4–7, the records checksum digest,
the run's `started_at`/`ended_at`, and the wall times. Then:

```bash
dc down --volumes --remove-orphans && rm -f "$RUN_JSON"
unset POSTGRES_PORT REDIS_PORT API_PORT WEB_PORT
```

No real payload leaves the throwaway database; 03.9 fetches again under its own run.

## Error codes

Every command prints JSON with `error.code` (and, for a provider failure,
`error.code = SOURCE_ERROR` with `provider_code`) and exits 1; a malformed `--pin` is a
usage error (exit 2). Error texts never contain the pin, a URL or a response.

| Code (`error.code` / `provider_code`) | When | Request sent? | Action |
|---|---|---|---|
| `FETCH_TOO_SOON` | a run of the scope started less than 24 h ago, failed runs included | no | stop; do not retry within 24 h of that run's `started_at` |
| `SOURCE_ERROR` / `SOURCE_NOT_FOUND` | 404: a wrong pin, or the file is not at that commit | yes (1) | stop, do not retry within 24 h; check the pin |
| `SOURCE_ERROR` / `INVALID_SCHEMA` | not JSON, an unexpected media type, or not the `matches` shape (upstream drift) | yes (1) | stop, do not retry within 24 h; open a follow-up |
| `SOURCE_ERROR` / `SOURCE_RATE_LIMITED` | 429 | yes (1) | stop, do not retry within 24 h |
| `SOURCE_ERROR` / `SOURCE_UNAVAILABLE`, `SOURCE_TIMEOUT` | 5xx, connection failure, timeout | yes (1) | stop, do not retry within 24 h |
| `SOURCE_ERROR` / `UNEXPECTED_REDIRECT`, `RESPONSE_TOO_LARGE`, `SOURCE_UNAUTHORIZED`, `SOURCE_REJECTED_REQUEST` | 3xx, a body over 2 MiB, 401/403, another 4xx | yes (1) | stop, do not retry within 24 h; open a follow-up |
| `INGESTION_CONFLICT` (run `error_code` `TOO_MANY_ISSUES`), `INTERNAL_ERROR` | over 1000 rejected or duplicate records in the run; an unexpected failure (exit 3) | yes (1) | stop, do not retry within 24 h; open a follow-up |
| `UNKNOWN_SOURCE`, `SOURCE_USAGE_NOT_PERMITTED`, `SOURCE_NOT_ENABLED`, `PROVIDER_SOURCE_MISMATCH` | the source is missing, not approved with storage, not in `REAL_SOURCES`, or the wrong kind | no | fix the registration (step 3); stop if unsure |
| `SEASON_NOT_OFFERED`, `DRY_RUN_FETCH_REFUSED`, `FILE_NOT_ALLOWED`, `PIN_NOT_APPLICABLE` | a command error, refused before any connection | no | fix the command |
| `RUN_IN_PROGRESS` | another run holds the scope | no | wait for it; never run two at once |

A provider error leaves a `failed` run: `ingest report` shows its `error_code`, and the
24 h limit applies to it as to a succeeded run.
