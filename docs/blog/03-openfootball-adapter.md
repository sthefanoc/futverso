# The first real adapter: openfootball, one pinned file at a time

Until now every byte Futverso ingested was fictional. The pipeline was built and tested
against synthetic CSV files and a fictional HTTP feed on `.example` hosts, and two guards
made sure it stayed that way: `ensure_ingestible` refused any non-synthetic source, and
the HTTP settings refused any host outside `.example`.

Gate G1 ([ADR-029](../adr/ADR-029-g1-licence-gate-and-first-sources.md)) chose the first
real source: [openfootball `football.json`](https://github.com/openfootball/football.json),
public-domain (CC0 1.0) match data. Task 03.8a built what G1 required first (staged
purge, takedown, the `source` CLI). Task 03.8b, described here, adds the adapter itself,
and lifts the two guards without opening anything else. Its tests never touch the real
host.

## One host, in code, for one source

The tempting path was to reuse `INGEST_HTTP_BASE_URL` and `INGEST_HTTP_ALLOWED_HOSTS`. That
would put a real host one environment variable away from the fictional feed's harness.
Instead the real host lives in code, keyed by the source slug:

```python
REAL_SOURCES: dict[str, PinnedHost] = {
    OPENFOOTBALL_SLUG: PinnedHost(
        host="raw.githubusercontent.com",
        prefix="/openfootball/football.json/",
        min_fetch_interval=timedelta(days=1),
    ),
}
```

`pinned_policy` turns that entry plus a commit pin into an `HttpPolicy`. The harness gained
three fields: `allowed_path_prefix`, `accepted_media_types` and `user_agent`. The prefix
check runs before any send, after httpx has merged and normalised the URL:

```python
prefix = self._policy.allowed_path_prefix
path = request.url.path
if prefix is not None and (
    not path.startswith(prefix)
    or request.url.port is not None
    or {".", ".."} & set(path.split("/"))
):
    raise HostNotAllowedError("The request's path is not allowed.")
```

A test feeds it `../other/…`, `%2e%2e/%2e%2e/x.json`, the same host at another commit,
another repository on the same host, `github.com` and plain `http`. Every one is refused
with zero requests recorded.

`raw.githubusercontent.com` serves `.json` files as `text/plain; charset=utf-8`. The
orchestrator's single capture confirmed it. So the openfootball policy accepts
`text/plain` as well as `application/json`, and still parses the body as strict JSON. The
fictional feed's policy keeps the old default: JSON only.

## The pin is the cache

Every URL carries a full commit SHA:

```text
https://raw.githubusercontent.com/openfootball/football.json/<40 hex>/2025/br.1.json
```

`--pin` is a required CLI flag, not a setting, so the audit line and the JSON result show
it. It must match `^[0-9a-f]{40}$`: a 12-character short SHA, an uppercase SHA or a
branch name is a usage error (exit 2). The same URL becomes each record's
`reference_uri`, so every stored row names the exact commit it came from. Because the
content at a pinned commit never changes, the ETag debt row from 03.7 is now simply "not
needed while pinned".

## Allow-list first, then everything else

ADR-029 says player names (`goals1`, `goals2`) are personal data and must never be
stored. A deny-list would miss the next new key. So the very first thing the provider
does with an item is project it:

```python
TEXT_KEYS = ("round", "date", "time", "team1", "team2")
SCORE_KEYS = ("ft", "ht", "et", "p")

def project(item: object) -> tuple[dict[str, str | None], dict[str, Pair]]:
    if not isinstance(item, dict):
        raise _ItemError("item", "dict_type")
    data = cast("dict[str, object]", item)
    kept = {key: data[key] for key in (*TEXT_KEYS, "score") if key in data}
    return _texts(kept), _scores(kept.get("score"))
```

The stored raw payload always has exactly nine keys: the five texts and `score_ft`,
`score_ht`, `score_et`, `score_p` (as `"2-1"` or null). The hand-made fixture plants
`SENTINELA-*` strings in `goals1`, `goals2`, `ground`, an unknown key, an unknown score
key and a non-object item. The integration test then searches the stored rows:

```sql
SELECT count(*) FROM source_record   WHERE payload::text            LIKE '%SENTINELA%';
SELECT count(*) FROM staging_record  WHERE normalized_payload::text LIKE '%SENTINELA%';
SELECT count(*) FROM ingestion_issue WHERE details::text            LIKE '%SENTINELA%';
```

All three return 0, and so does `payload ? 'goals1' OR payload ? 'goals2'`.

## What a match becomes

From the real excerpt (the first match of Série A 2025, at the pinned commit):

```json
{
  "external_id": "2025/br.1:São Paulo FC~SC Recife",
  "competition_ref": "br.1",
  "season_ref": "2025/br.1",
  "stage_ref": "league",
  "round_ref": "Matchday 1",
  "home_ref": "São Paulo FC",
  "away_ref": "SC Recife",
  "status": "finished",
  "time_precision": "exact",
  "scheduled_at": "2025-03-29T21:30:00Z",
  "local_date": "2025-03-29",
  "regular": {"home": 0, "away": 0}
}
```

A few choices are visible here:

- **The season reference carries the competition** (`2025/br.1`). Scopes are
  `season:<ref>` per source, and a bare `2025` would collide as soon as a second league
  is added. It is also the file path.
- **The external id is the pairing**, `<season>:<home>~<away>`. In a double round-robin
  each ordered pair plays once, so the id survives a reschedule. A renamed club upstream
  changes it, and the record goes to quarantine instead of silently merging.
- **One stage, `league`**, so the operator maps the stage once.
- **Time zones are per competition** (`br.1` → `America/Sao_Paulo`). 18:30 local is
  21:30Z. A date without a time is `date_only`, and no date at all is `unknown`. `tzdata`
  became a runtime dependency, because the slim image may have no system zoneinfo.

## Lifting the guard without opening it

The old rule was a single line: `if not source.is_synthetic: raise`. Removing it alone
would let the CSV provider "sync" a real source from a local file. Instead, every
provider now declares what it serves:

```python
@property
def synthetic(self) -> bool: ...
```

`ensure_ingestible` then checks, in order:

1. the source exists;
2. the provider's slug is the source's;
3. a real source is in `REAL_SOURCES`;
4. `provider.synthetic == source.is_synthetic`;
5. the licence allows storage.

So the CSV and fictional providers still refuse a real source (`PROVIDER_SOURCE_MISMATCH`),
the openfootball provider refuses a synthetic one, and the worker, which only builds CSV
providers, can never fetch a real file. Publication keeps rule 3, and `publish_release`
already demands storage and display. In 03.8 nothing real is published anyway: there is
no real catalog yet, so every record stays quarantined (`unresolved`) until 03.9.

## Once a day, and never in a dry run

ADR-029 allows one request per file per day. The fetcher's request budget only lives as
long as one process, so the limit is persistent. Inside the scope lock, before a run
opens:

```python
latest = await session.scalar(
    select(func.max(IngestionRun.started_at)).where(
        IngestionRun.source_id == source_id, IngestionRun.scope == scope
    )
)
if latest is not None and latest > now - interval:
    raise FetchTooSoonError("This scope was fetched too recently; try again later.")
```

Failed runs count too: a run that reached the host and got a 503 still sent a request.
The policy makes one attempt per request, with a budget of one request per planned season.

`--dry-run` is refused for a real source. A dry run rolls back everything, including the
`ingestion_run` row the daily check reads, while the HTTP request still goes out. That
would make the daily limit unenforceable.

## Testing without the network

The real excerpt was captured once by the orchestrator, with one documented `curl`, and
trimmed to 8 matches and 6 fields. Its provenance (pin, date, CC0, SHA-256) is committed
next to it. CI only ever sees it through `httpx.MockTransport`, with the real
`Content-Type`. pytest-socket stays on, so a test that tried the host would fail.

```text
$ ingest backfill --source openfootball-football-json --http --pin d2e7…fa20 \
    --season-ref 2025/br.1 --actor cli:ops
{"provider": "openfootball", "pin": "d2e7…fa20", "requests": 1, … "staged": 8, "unresolved": 8}

$ ingest backfill … (again, at once)
{"error": {"code": "FETCH_TOO_SOON", …}, "requests": 0, "pin": "d2e7…fa20", …}
```

Task 03.8c fixes the Compose HTTP defaults, shows attribution in coverage and writes the
runbook. Then the orchestrator makes the first real fetch, by hand, of one file.
