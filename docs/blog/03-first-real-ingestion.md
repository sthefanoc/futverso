# Preparing the first real ingestion: a runbook, an attribution and a Compose fix

Task 03.8b gave Futverso its first real adapter: openfootball `football.json`, CC0 1.0
match data fetched from one host, at one pinned commit, at most once a day per file. Its
tests never touched the real host. Task 03.8c, described here, prepares the moment the
real host is touched for the first time: one request for `2025/br.1.json` (Brasileiro
Série A 2025), staged and reconciled, never published.

The task has three parts: a Compose default that would have stopped the API from starting
outside `local`, the courtesy attribution that the licence gate asked for, and the
runbook. The run itself is made by the orchestrator after this task merges; its evidence
lands in the progress document.

## A Compose default that only worked in `local`

Since 03.7 the Compose `api` service pointed the HTTP harness at the fictional feed by
default:

```yaml
INGEST_HTTP_BASE_URL: ${INGEST_HTTP_BASE_URL:-http://feed.futverso.example:8080/v1}
INGEST_HTTP_ALLOWED_HOSTS: ${INGEST_HTTP_ALLOWED_HOSTS:-feed.futverso.example}
INGEST_HTTP_API_KEY: ${FICTIONAL_FEED_API_KEY:-fictional-key}
```

Settings validation accepts plain `http` only when `APP_ENV` is `local` or `test`. So the
first time someone started the stack with `APP_ENV=staging`, the API would refuse its own
defaults and never become healthy. It was listed as debt since 03.7b.

The defaults are now blank, and blank reads as unset (the harness is off):

```yaml
INGEST_HTTP_BASE_URL: ${INGEST_HTTP_BASE_URL:-}
INGEST_HTTP_ALLOWED_HOSTS: ${INGEST_HTTP_ALLOWED_HOSTS:-}
INGEST_HTTP_API_KEY: ${INGEST_HTTP_API_KEY:-}
INGEST_HTTP_MIN_INTERVAL_SECONDS: ${INGEST_HTTP_MIN_INTERVAL_SECONDS:-1.0}
```

The fictional values travel only with the commands that use the feed. `make
ingest-backfill` reads the key back from the feed container, so both sides use the same
`.env` interpolation, and hands it over through the environment rather than the command
line:

```make
FICTIONAL_FEED_ENV := -e INGEST_HTTP_BASE_URL=http://feed.futverso.example:8080/v1 \
	-e INGEST_HTTP_ALLOWED_HOSTS=feed.futverso.example -e INGEST_HTTP_MIN_INTERVAL_SECONDS=0 \
	-e INGEST_HTTP_API_KEY
ingest-backfill:
	$(COMPOSE) --profile fictional-feed up --detach --wait --wait-timeout 60 fictional-feed
	@key="$$($(COMPOSE) --profile fictional-feed exec -T fictional-feed \
		printenv FICTIONAL_FEED_API_KEY)" && \
	INGEST_HTTP_API_KEY="$$key" $(COMPOSE) exec -T $(FICTIONAL_FEED_ENV) api \
		python -m futverso.cli.admin ingest backfill $(INGEST_ARGS)
```

`-e INGEST_HTTP_API_KEY` without a value copies the variable from the caller's environment,
so the key never shows up in `ps`. The compose smoke test does the same in its
`backfill()` helper.

Two checks keep it fixed. A unit test loads `Settings` from the environment exactly as
Compose now sets it, with `APP_ENV=staging`, and shows that the former default fails. A
new smoke step, "api settings outside local", resolves the Compose file with
`--env-file /dev/null` (no `.env`), checks that the three values are empty, and loads the
settings inside the API image:

```bash
dc run --rm --no-deps -T -e APP_ENV=staging api python -c 'from futverso.core.config import Settings
s = Settings()
assert (s.APP_ENV, s.INGEST_HTTP_BASE_URL, s.INGEST_HTTP_API_KEY) == ("staging", None, None)'
```

A second new step shows the other side: a plain `docker compose exec api ... ingest
backfill --http` now fails with `HTTP_NOT_CONFIGURED`, as intended.

## Attribution in coverage (D9)

CC0 asks for nothing, but the licence gate chose to credit the source anyway (decision
D9): "Match data: openfootball football.json, public domain (CC0 1.0)". `GET /sources`
and the `source_refs` of a match already carried the attribution. The coverage of a
season listed its sources without it.

`CoverageSource` gains one nullable field:

```python
class CoverageSource(BaseModel):
    source: str = Field(description="The source's slug (see /sources).")
    licence_state: LicenceState
    fixtures_observed: int
    scores_observed: int
    last_published_at: datetime
    attribution: str | None = Field(
        description="Credit to show next to the source's data (as in /sources)."
    )
```

The value comes from the provenance read facade (`SourceSummary.attribution`), the same
one coverage already uses to decide which sources are display-approved. Only those are
listed, so a source that loses display approval takes its attribution with it. The field
is deliberately not part of the internal coverage report: that report has a checksum that
certifications pin, and adding a display string to it would have made every existing
certification look stale. The OpenAPI document and the TypeScript client are regenerated.

## The runbook

[`docs/runbooks/openfootball.md`](../runbooks/openfootball.md) is written for an operator
who has never seen the code. Every step is a command with its expected output, and the
commands were checked against the CLI on `staging` (`source register`, `source review
--uses all`, `ingest backfill --http --pin`, `source purge --raw --staged --before
<ISO time>`, `source takedown`).

The shape of the run:

1. A throwaway Compose project (`docker compose -p futverso-openfootball-run`, other
   ports), never the development database.
2. The pin `d2e7f3a19cc33c927bc094a6206e6251475cfa20`: the commit the licence review and
   the test excerpt were taken at. A newer commit would need a new licence check.
3. The source row exactly as ADR-029 wrote it, including the 369-character licence note.
4. One `ingest backfill`. Expected: 1 request, 380 records seen and staged, 0 rejected,
   380 unresolved (nothing is mapped yet: 20 clubs, 1 season, 1 stage and 38 rounds).
5. Verification in SQL: no `goals1`/`goals2` in any stored payload, every
   `reference_uri` names the pin, and a digest of the record checksums to record.
6. A second run the same day: `FETCH_TOO_SOON`, no request.
7. A takedown drill on the same database: reject, purge raw and staged payloads, take
   down, then check that no payload is left and `GET /sources` omits the source.
8. Record the evidence, then `docker compose down --volumes`.

The error table matters most. A real source is fetched with one attempt per request, and
any `ingestion_run` of the scope started in the last 24 hours blocks the next fetch,
failed runs included. So the rule for every error code (`SOURCE_NOT_FOUND` for a bad pin,
`INVALID_SCHEMA` for upstream drift, `SOURCE_RATE_LIMITED`, `FETCH_TOO_SOON` and the
rest) is the same: stop, and do not retry within 24 hours. That includes `--resume`: a
failed run is not a free retry.

## Proving that nothing reaches GitHub

CI must never contact the real host. Two smoke steps (planned in 03.8b, added here) run
the real command on the throwaway smoke database:

```bash
real_args=(ingest backfill --source openfootball-football-json --http
  --pin 0000000000000000000000000000000000000000 --season-ref 2025/br.1 --actor smoke:of)
```

Unregistered, it fails with `UNKNOWN_SOURCE`. Registered but pending, it fails with
`SOURCE_USAGE_NOT_PERMITTED` before the fetcher is used. Then the step greps the
command output and every service log for `raw.githubusercontent.com` and
`openfootball/football.json`: no match.

## Two decisions still open

Where and when the run happens (N13) and whether its database is kept (N14) are owner
decisions. ADR-031 records the plan's defaults, marked as pending owner confirmation
before merge: the orchestrator runs it after this task merges, on a local Compose stack at
`staging` HEAD with a database nobody else uses, and the database is discarded once the
counts and checksums are written down. Real data then reaches no shared database before
03.9, which maps the real catalog and publishes the first certified editions.
