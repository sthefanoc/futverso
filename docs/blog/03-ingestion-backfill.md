---
title: "A resumable backfill without a state table"
slug: ingestion-backfill
date: 2026-12-25
tags: [python, sqlalchemy, httpx, docker-compose, data-pipelines, football]
summary: "How Futverso backfills several seasons of a source with one admin command: the source is checked before any request, each season is synced and reconciled in turn, the latest ingestion run of a scope is its resume state, and a fictional HTTP feed runs as a Compose service on a reserved .example name. Fictional data only."
status: draft
---

# A resumable backfill without a state table

## Context

Task 03.7a gave Futverso an HTTP harness: one sequential httpx client with a deadline,
full-jitter retries, `Retry-After`, a request budget and a host allow-list, tested against
a fictional feed served in process ([the previous post](03-http-ingestion-harness.md)).
What was missing was the operator's side: "load every season of this competition, and if
it stops halfway, carry on from where it stopped". Task 03.7b adds that command,
`ingest backfill`, runs the fictional feed as a Compose service, and checks the whole path
in the full-stack smoke test.

Three rules shaped it:

- **The licence gate comes first.** Until the owner approves real sources, only synthetic,
  approved sources can be ingested. A refused source must not cause a single request, not
  even the one that lists its seasons.
- **No new table.** Ingestion already records one `ingestion_run` per sync, with its scope
  (`season:2033`), its status and the cursor of the last committed page.
- **Never publish.** A backfill stages and reconciles; `ingest approve` stays a manual step.

## The command

```bash
python -m futverso.cli.admin ingest backfill --source futverso-demo --http \
  --competition-ref liga-ficticia-demo --actor cli:you [--limit N] [--max-pages N] \
  [--resume] [--dry-run]
```

It is a subcommand of the existing admin CLI rather than a new entry point, so it inherits
the JSON output, the audit line on stderr, `--dry-run` (every write rolled back), the
required `--actor` and the exit codes. `--http` reads the fictional feed through the
harness; `--file FEED` reads a packaged CSV instead, through the same feed allow-list as
`ingest sync`.

## Check the source before anything else

The source check used to be a private step of `service.sync`. Discovery calls the provider
before any sync, so the check became public and runs first:

```python
async def backfill(session, *, provider, source_id, actor, competition_ref=None,
                   season_refs=(), resume=False, limit=None, max_pages=None):
    report = BackfillReport(competition_ref)
    await service.ensure_ingestible(session, source_id, provider_slug=provider.source_slug)
    try:
        seasons = await plan_seasons(provider, competition_ref, season_refs)
    except AppError as exc:
        report.requests = _requests(provider)
        raise BackfillFailedError(exc, report, None) from None
    ...
```

The integration test counts the transport's calls: a non-synthetic source, a source whose
licence does not allow storage and an unknown slug all fail with zero requests.

```python
@pytest.mark.parametrize(("source", "code"), [
    ({"synthetic": False}, "SOURCE_NOT_ENABLED"),
    ({"uses": None}, "SOURCE_USAGE_NOT_PERMITTED"),
    (None, "UNKNOWN_SOURCE"),
])
async def test_the_licence_gate_runs_before_any_request(cli, feed, session, source, code):
    if source is not None:
        await feed_source(session, **source)
    exit_code, body = await cli(*ALL)
    assert (exit_code, body["error"]["code"], feed.paths) == (1, code, [])
```

## The latest run is the state

For each season the backfill reads the latest `ingestion_run` of its scope:

```python
latest = await queries.latest_run(session, source_id, scope)
status = None if latest is None else RunStatus(latest.status)
if resume and status == RunStatus.SUCCEEDED:
    report.seasons.append(SeasonResult(season_ref, "skipped"))
    continue
resume_run_id = latest.id if resume and latest and status == RunStatus.FAILED else None
result = await scheduled.sync_and_reconcile(
    session, provider=provider, source_id=source_id, season_ref=season_ref,
    actor=actor, resume_run_id=resume_run_id, max_pages=max_pages,
)
```

- With `--resume`, a succeeded season is skipped and a failed one continues **from its
  committed cursor, in the same run**: the run service commits the cursor only once a page
  is fully staged, so nothing is staged twice.
- Without `--resume`, every season is synced again. That is cheap and safe: staging is
  idempotent by checksum, so unchanged rows are counted, not written.
- A succeeded scheduled sync also counts as done. That is the price of having no table
  of its own, and it is recorded as debt for the first real backfill.

`sync_and_reconcile` is the provider-generic core that the CSV path (`ingest sync` and the
scheduled worker task) now delegates to, so all three share one sync-then-reconcile path.

## Chunks, limits and the first failure

`--max-pages` is passed to each sync. A season that reaches it ends `failed` with
`PAGE_LIMIT_REACHED`, and the backfill stops there, which turns a large backfill into small,
resumable steps. The test walks one season of ten rows, four per page:

```python
for resume in (False, True):  # pages 1 and 2 of 3: page limit, then resumed
    with pytest.raises(backfill.BackfillFailedError) as caught:
        await backfill.backfill(session, provider=provider, source_id=source.id,
                                actor="cli:ops", season_refs=["2033"],
                                resume=resume, max_pages=1)
    ...
report = await backfill.backfill(..., resume=True, max_pages=1)  # page 3 of 3
assert (final.run.status, final.run.pages_done, final.run.records_staged) == (
    "succeeded", 3, 10)
assert len(run_ids) == 1  # one run, resumed twice
```

`--limit N` caps the seasons synced or resumed in one call (skipped seasons do not count)
and lists the rest in `remaining`. Any failure stops the backfill: a provider error
(with its fixed `provider_code`, `retryable` and `retry_after_s`), a busy scope
(`RUN_IN_PROGRESS`), the page limit. The command exits 1 with the seasons done so far, the
failed season, its latest run, `remaining` and the number of HTTP requests sent.

## What the output looks like

A fictional run with `--limit 1`, then `--resume`:

```json
{"ok": true, "command": "ingest backfill", "dry_run": false, "result": {
  "provider": "http", "source": "futverso-demo", "competition_ref": "liga-ficticia-demo",
  "seasons": [{"season_ref": "2032", "action": "synced",
    "run": {"status": "succeeded", "pages_done": 1, "records_staged": 6,
            "records_unchanged": 0, "has_cursor": false, "...": "..."},
    "reconciliation": {"records": 6, "outcomes": {"unresolved": 6, "...": 0}}}],
  "remaining": ["2033"], "requests": 2, "complete": false}}
```

```json
{"result": {"seasons": [
  {"season_ref": "2032", "action": "skipped", "run": null, "reconciliation": null},
  {"season_ref": "2033", "action": "synced", "run": {"records_staged": 10, "...": "..."}}],
  "remaining": [], "requests": 2, "complete": true}}
```

`requests` counts every HTTP request of the invocation, retries included: one fetcher (one
budget and one spacing) serves the whole backfill.

## The fictional feed as a Compose service

The feed app from 03.7a now runs in Compose, from the API image, behind a profile:

```yaml
fictional-feed:
  image: futverso-api:local
  pull_policy: never
  profiles: ["fictional-feed"]
  command: ["uvicorn", "--factory", "futverso.seed.fictional_feed:create_app",
            "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
  environment:
    APP_ENV: ${APP_ENV:-local}
    FICTIONAL_FEED_API_KEY: ${FICTIONAL_FEED_API_KEY:-fictional-key}
  networks:
    default:
      aliases: [feed.futverso.example]
```

The network alias is a reserved RFC 2606 name, so the pre-licence host rule
(`.example` hosts only) accepts it, and no port is published: only containers on the
Compose network reach it. The `api` service's `INGEST_HTTP_*` defaults point at
`http://feed.futverso.example:8080/v1`. Plain http is accepted only while `APP_ENV` is
`local` or `test`. The key is deliberately low-entropy (`fictional-key`), so the secrets
scan does not need an exception.

## The smoke test

The Compose smoke test starts the profile and, after the scheduled-job steps (which read
the scope's latest run, so they must come first), adds:

| Step | Expectation |
|---|---|
| backfill dry run | both seasons, `complete`, nothing staged |
| backfill over http | `2032/synced/0/6,2033/synced/0/10`: the CSV syncs earlier staged every row, and the HTTP rows have the same checksums |
| backfill resume | both `skipped`, one request (discovery) |
| backfill unauthorized | a wrong key: exit 1, `SOURCE_UNAUTHORIZED`, one request, neither the key nor the host printed |
| backfill never publishes | `dataset_version` still 13 |
| no secrets in logs | the database password and both keys absent from every service log |

## One leak the tests caught

The secrets test runs the command with pytest's log capture at DEBUG and asserts that
neither the key nor the feed host appears anywhere. It failed: httpx logs every request
URL at INFO, and the admin CLI, unlike the API and the worker, never calls
`configure_logging`, which is where 03.7a raised the httpx loggers to WARNING. The fix is a
small public helper that the backfill calls before it builds its client:

```python
def quiet_http_loggers() -> None:
    for name in _QUIET_LOGGERS:  # ("httpx", "httpcore")
        logging.getLogger(name).setLevel(logging.WARNING)
```

## What is left

- Resume trusts the latest run of a scope, so a succeeded scheduled run makes `--resume`
  skip it (debt for the first real backfill, 03.9).
- A dry-run backfill holds one outer transaction across all its seasons: fine for fictional
  sizes, worth revisiting for real ones.
- Real sources wait for the licence gate (G1). After it, 03.8 writes the first real
  adapter against this harness and lifts the synthetic-only guard by an ADR amendment.
