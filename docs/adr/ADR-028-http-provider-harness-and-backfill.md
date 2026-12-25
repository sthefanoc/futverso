# ADR-028: HTTP provider harness and the backfill command

- Status: Accepted (D3 amended by 03.8b). Decisions D1–D14 below use the recommended
  defaults of the 03.7 plan and were **approved by the owner on 2026-12-25**.
- Date: 2026-12-25
- Scope: 03.7a (the HTTP harness) and 03.7b (the backfill command, the Compose feed service
  and the smoke steps).

## Amended by 03.8b

[ADR-031](ADR-031-openfootball-adapter.md): `INGEST_HTTP_*` keeps the D3 `.example`-only
rule. A real host is a code constant in `ingestion/providers.REAL_SOURCES`, used for one
approved real source only (`raw.githubusercontent.com` under
`/openfootball/football.json/<pin>/` for `openfootball-football-json`); the harness checks
the path prefix before any send. `HttpPolicy` gains `allowed_path_prefix`,
`accepted_media_types` and `user_agent`. D6 is partly resolved (a per-scope daily check);
D7 is not needed while the URL is pinned to a commit.

## Context

ADR-027 kept the job backoff deterministic and left "jitter, `Retry-After` and quota
handling" to the HTTP harness. [docs/03-ingestion.md](../03-ingestion.md) asks for an
httpx `Timeout` and a configured maximum concurrency, exponential retries with jitter for
network errors, 429 and 5xx honouring `Retry-After`, no endless retries on 401, 403 or an
invalid schema, credentials never exposed, and a backfill CLI. The first real source (03.8)
waits for the licence gate (G1), so the harness must work, and be tested, against a
fictional `.example` feed only, without any network access.

## Decision

### Owner decisions (approved by the owner on 2026-12-25)

1. **D1 Split:** 03.7a builds the harness; 03.7b adds `ingest backfill`, the Compose feed
   service and the smoke steps.
2. **D2 httpx at runtime:** `httpx>=0.29.0` moves from the dev group to the project
   dependencies (the lock keeps 0.29.0; httpcore and certifi become runtime packages).
3. **D3 Pre-G1 host rule:** every `INGEST_HTTP_ALLOWED_HOSTS` entry is `example` or ends in
   `.example` (RFC 2606); the base URL host must be listed, without userinfo, query or
   fragment; the scheme is `https`, and `http` only when `APP_ENV` is `local` or `test`.
   03.8 relaxes this by amendment, for an approved host only.
4. **D4 In-process retries:** 3 attempts per request; full jitter
   `uniform(0, min(cap, 2^(n-1)))` with cap `INGEST_HTTP_MAX_RETRY_WAIT_SECONDS` (30);
   only 408, 429, 5xx, timeouts and transport errors retry; a `Retry-After` (seconds or an
   HTTP-date) up to the cap is waited for, a longer one is raised at once with
   `retry_after_s` (429: `SOURCE_RATE_LIMITED`, 503: `SOURCE_UNAVAILABLE`).
5. **D5 `Retry-After` reaches the job:** `countdown = min(600, max(backoff_seconds(n),
   ceil(retry_after_s)))` (amends ADR-027; still under the 3,600 s visibility timeout).
6. **D6 Spacing and budget:** `INGEST_HTTP_MIN_INTERVAL_SECONDS` (1.0) between requests of
   one fetcher and `INGEST_HTTP_MAX_REQUESTS` (500) per fetcher, retries included
   (`REQUEST_BUDGET_EXHAUSTED`, not retryable). A cross-process daily quota is debt (03.8).
7. **D7 No ETag / `If-None-Match`:** checksum dedup already writes nothing for an unchanged
   page, and caching bodies would store licensed data before G1. Debt (03.8).
8. **D8** `ingest backfill` is an admin CLI subcommand (03.7b).
9. **D9** Backfill resume uses the latest `ingestion_run` of each `season:<ref>` scope, no
   new table (03.7b).
10. **D10 No scheduled HTTP scopes:** the worker stays CSV-only; the retry flags and the
    countdown are proven by unit and integration tests through `classify` and `execute`.
11. **D11 Fictional feed:** `futverso/seed/fictional_feed.py` ships in the API image and
    refuses to build outside `local` and `test`; its Compose service comes in 03.7b.
12. **D12** This ADR, amending ADR-027 and ADR-022 (and ADR-021 in 03.7b).
13. **D13** The backfill takes `--http` or `--file` (03.7b).
14. **D14 Strictly sequential:** one request in flight per fetcher; this is the configured
    maximum concurrency of the spec.

### The harness (`modules/ingestion/http_client.py`)

- `HttpPolicy` (frozen; the base URL and hosts are kept out of `repr`) is built by
  `http_policy(settings)`, which raises `HTTP_NOT_CONFIGURED` when the base URL or the
  allowed hosts are unset. `deadline_s` is three times the timeout.
- `HttpFetcher(policy, *, transport, rng, clock, now, sleep)` wraps one
  `httpx.AsyncClient(follow_redirects=False, trust_env=False)` with
  `Accept: application/json` and `User-Agent: futverso-ingestion`. It is not safe for
  concurrent calls: one request in flight (D14). `trust_env=False`
  ignores proxy variables and `.netrc`. The API key is added per request in
  `INGEST_HTTP_API_KEY_HEADER`; never in a URL, a log or an error.
- Before anything is sent, the request's scheme and host are checked against the policy
  (`HOST_NOT_ALLOWED`, nothing sent). Each attempt is counted against the budget, spaced
  by `min_interval_s`, and runs (send and body) under `asyncio.timeout(deadline_s)`.
- Bodies are streamed: a `Content-Length` over `max_response_bytes` is refused unread, and
  the decoded bytes are counted, so a compressed bomb is capped too. The body must be
  `application/json` and a JSON object.
- Every httpx exception becomes a `ProviderError` with a fixed text, raised `from None`:
  httpx messages contain URLs. The `httpx` and `httpcore` loggers are set to WARNING by
  `configure_logging` (they log request URLs at INFO).
- Randomness, the monotonic clock, the wall clock and `sleep` are injected; tests use a
  seeded `random.Random`, a fake clock and `httpx.MockTransport` or `ASGITransport`.

### Error codes

| Condition | Code | `retryable` | Retried in process |
|---|---|---|---|
| Host or scheme not allowed, or an invalid URL | `HOST_NOT_ALLOWED` | no | — (nothing sent) |
| HTTP settings missing | `HTTP_NOT_CONFIGURED` | no | — |
| 3xx | `UNEXPECTED_REDIRECT` | no | no |
| 401, 403 | `SOURCE_UNAUTHORIZED` | no | no |
| 404 | `SOURCE_NOT_FOUND` | no | no |
| other 4xx (and 1xx) | `SOURCE_REJECTED_REQUEST` | no | no |
| 408, 5xx, transport error | `SOURCE_UNAVAILABLE` | yes | yes |
| timeout or deadline | `SOURCE_TIMEOUT` | yes | yes |
| 429 | `SOURCE_RATE_LIMITED` (+ `retry_after_s`) | yes | yes, within the cap |
| body over the cap | `RESPONSE_TOO_LARGE` | no | no |
| budget spent | `REQUEST_BUDGET_EXHAUSTED` | no | no |
| not JSON, undecodable body, bad shape, bad `next_cursor`, page too large | `INVALID_SCHEMA` | no | no |
| bad input cursor | `INVALID_CURSOR` | no | no |

`ProviderError` gains an optional per-instance `retry_after_s`; `IngestionSourceError`
carries it from `service.sync`, and `workers.ingestion.classify` puts it in the `Outcome`.

### The fictional provider and feed

- `FictionalHttpProvider(fetcher, *, source_slug, page_size=200)` implements
  `FootballProvider` over the feed and is an async context manager that closes the
  fetcher. Match items must have exactly the CSV `HEADER` keys with string or null values
  (`""` reads as missing, like the CSV); they go through the CSV provider's now public
  helpers (`row_to_match`, `RowError`, `rejected_row`, `field_errors`), so both providers
  produce the same DTO and checksum for a row. A bad item becomes an `INVALID_RECORD` row
  with locations and types only. Cursors are `v1:<offset>`; a bad input cursor is
  `INVALID_CURSOR`, a bad `next_cursor` or an oversized page `INVALID_SCHEMA`. Both fit
  the `ingestion_run.cursor` CHECK.
- `futverso.seed.fictional_feed:create_app` serves every packaged demo CSV as JSON pages
  (`/healthz`, `/v1/competitions`, `/v1/competitions/{ref}/seasons`,
  `/v1/seasons/{ref}/matches`), returns 404 for unknown refs and 400 for a bad cursor or
  page size, needs `FICTIONAL_FEED_API_KEY` (compared with `hmac.compare_digest`) when it
  is set, has no OpenAPI document and refuses to build outside `local` and `test`.

### Configuration

`INGEST_HTTP_BASE_URL`, `INGEST_HTTP_ALLOWED_HOSTS` (comma-separated, at most 10),
`INGEST_HTTP_API_KEY` (`SecretStr`), `INGEST_HTTP_API_KEY_HEADER` (`X-Api-Key`),
`INGEST_HTTP_TIMEOUT_SECONDS` (10), `INGEST_HTTP_MAX_ATTEMPTS` (3),
`INGEST_HTTP_MAX_RETRY_WAIT_SECONDS` (30), `INGEST_HTTP_MIN_INTERVAL_SECONDS` (1.0),
`INGEST_HTTP_MAX_REQUESTS` (500) and `INGEST_HTTP_MAX_RESPONSE_BYTES` (5 MiB). All
unset or default means no HTTP provider. Validation errors never echo a value, and the
base URL and hosts are kept out of the settings `repr`.

### Backfill (03.7b)

```
python -m futverso.cli.admin ingest backfill --source SLUG (--http | --file FEED)
    (--competition-ref REF | --season-ref REF...) --actor HANDLE
    [--limit N] [--max-pages N] [--resume] [--dry-run]
```

- **Where (D8).** An admin CLI subcommand: JSON output, the audit line, `--dry-run`,
  `--actor` and the exit codes come with it. `modules/ingestion/backfill.py` holds the
  Celery-free orchestration (`plan_seasons`, `backfill`, `BackfillFailedError`); it imports
  no Celery, workers, `publish` or `matches` (a test checks it).
- **Order.** Before any connection the feed is checked: `--file` through the feed
  allow-list (`FILE_NOT_ALLOWED`), `--http` through `http_policy` (`HTTP_NOT_CONFIGURED`).
  Then the source is looked up (`UNKNOWN_SOURCE`) and `service.ensure_ingestible` runs
  **before any provider call, discovery included**: a non-synthetic or unapproved source
  never causes a request. Then the seasons: `list_seasons(--competition-ref)` in provider
  order, filtered to the `--season-ref` values when both are given (a ref outside the
  competition is refused), or the `--season-ref` values as given (at most 100, distinct).
- **Each season** goes through `scheduled.sync_and_reconcile`, the provider-generic core
  that `sync_scope` (the CSV wrapper of `ingest sync` and the worker) now delegates to.
- **Resume (D9).** No new table: the state is the latest `ingestion_run` of the
  `season:<ref>` scope. With `--resume`, a `succeeded` latest run is `skipped` (a succeeded
  scheduled run counts as done) and a `failed` one is `resumed` from its committed cursor
  with the same run id. Without `--resume` every season is synced again, which is
  idempotent: unchanged rows are counted, not staged.
- **Limits.** `--limit` caps the seasons synced or resumed (skipped ones do not count); the
  rest are listed in `remaining`. `--max-pages` is passed to each sync; a season that reaches
  it stops the backfill with `PAGE_LIMIT_REACHED`, so `--max-pages 1 --resume` advances one
  page per call.
- **Failures.** The backfill stops at the first `AppError` (a provider failure as
  `SOURCE_ERROR` with `provider_code`, `retryable` and `retry_after_s`, `RUN_IN_PROGRESS`,
  `PAGE_LIMIT_REACHED`, a validation error) and exits 1 with `failed_season`, the latest
  `run` of that season, the `seasons` done so far (kept, unless `--dry-run`; a season
  stopped by the page limit is listed too, with its `failed` run), `remaining` (the failed
  season first) and `requests`. A refusal of the source itself (`UNKNOWN_SOURCE`,
  `SOURCE_NOT_ENABLED`, `SOURCE_USAGE_NOT_PERMITTED`) is a plain error: nothing was sent.
- **Output.** `{"provider": "http"|"csv", "source", "competition_ref", "seasons":
  [{"season_ref", "action": "synced"|"resumed"|"skipped", "run", "reconciliation"}],
  "remaining", "requests" (HTTP requests sent, retries included; null for CSV), "complete"}`.
- **Never publishes.** `ingest approve` stays manual. A `--dry-run` rolls every write back
  but still sends its HTTP requests (to the fictional feed only).
- **Providers (D13).** `--http` builds `FictionalHttpProvider` over one `HttpFetcher`
  (one budget and one spacing for the whole invocation); `--file` the CSV provider. Both
  produce the same checksums, so a CSV sync followed by an HTTP backfill stages nothing.
  `cli.ingest.http_transport` is a test seam for the HTTP transport. The command raises the
  `httpx` and `httpcore` loggers to WARNING itself (`quiet_http_loggers`), since the admin
  CLI does not run `configure_logging`.
- **Compose (D11).** The `fictional-feed` service (profile `fictional-feed`) runs
  `uvicorn --factory futverso.seed.fictional_feed:create_app` from the API image, with the
  network alias `feed.futverso.example` and no published port. The `api` service's
  `INGEST_HTTP_*` defaults point at it (`http://feed.futverso.example:8080/v1`, spacing 0,
  key `FICTIONAL_FEED_API_KEY`, default `fictional-key`). Plain http is valid only while
  `APP_ENV` is `local` or `test`: setting `APP_ENV` to `staging` or `production` in Compose
  without another base URL makes the settings invalid. `make ingest-backfill` starts the
  feed and runs the command in the `api` container.
- **Smoke.** compose-smoke starts the profile and, after the scheduled-job steps, runs a
  dry-run backfill, a backfill that stages nothing new (the scopes were staged by CSV),
  `--resume` (both seasons skipped, only the discovery request), a wrong key
  (`SOURCE_UNAUTHORIZED`, neither the key nor the host printed), checks `dataset_version`
  is still 13 and greps the feed keys in every service log.

## Amendments

- **ADR-027:** the classification table gains `SOURCE_TIMEOUT` and `SOURCE_RATE_LIMITED`
  (retry) and the non-retryable codes above (dead). The countdown is
  `min(600, max(backoff_seconds(n), ceil(retry_after_s)))`; without a `Retry-After` it is
  unchanged.
- **ADR-022:** beside the synthetic-only guard, the pre-G1 host rule (D3) limits what an
  HTTP provider can reach. 03.7b makes the source check public (`ensure_ingestible`),
  called by `sync` and by the backfill before any provider call.
- **ADR-021:** the admin CLI gains `ingest backfill` (03.7b).

## Consequences

- HTTP attempts multiply with job attempts (up to 3 × 4 requests per page); the budget and
  the spacing bound one fetcher, but there is no cross-process quota yet.
- The fictional feed ships in the API image, guarded by `APP_ENV`; only the
  `fictional-feed` Compose profile starts it.
- Backfill resume trusts the latest run of a scope, so a succeeded scheduled run makes
  `--resume` skip it; a dry-run backfill holds one outer transaction across its seasons.
- httpx is a runtime dependency, but no lifespan HTTP client exists: one fetcher per
  provider instance.

## Alternatives considered

- **aiohttp:** a new dependency, and no in-process test transport like `MockTransport`.
- **urllib:** synchronous and without a test transport.
- **A Redis or database daily quota:** shared state for a fictional feed; deferred to 03.8.
- **ETag caching:** would store licensed bodies before G1.
- **A backfill state table:** `ingestion_run` already records each scope's cursor, and its
  latest run is the scope's state (03.7b).
- **A separate backfill entry point:** would duplicate the admin CLI's output, audit,
  dry run and exit codes (03.7b).
- **Backfill without `--file`:** the CSV mode costs a few lines and tests the command
  without HTTP (03.7b).

## References

- [ADR-018](ADR-018-source-provenance-and-licence-gate.md),
  [ADR-022](ADR-022-ingestion-contract-runs-and-staging.md),
  [ADR-027](ADR-027-scheduled-ingestion-jobs.md) (amended here)
- [docs/03-ingestion.md](../03-ingestion.md)
