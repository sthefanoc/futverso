# The first real fetch that did not happen, and why that is fine

*Stage 03, task 03.8 (first openfootball run, attempt 1).*

Task 03.8c gave Futverso a runbook for its first real data fetch: one pinned request for
the 2025 Série A file of [openfootball `football.json`](https://github.com/openfootball/football.json),
staged and reconciled, never published. On 2026-12-26 the orchestrator ran it. The single
request failed in 222 milliseconds, and nothing was stored. This post records what happened
and why the failure is the system doing its job.

## What ran

The run followed [`docs/runbooks/openfootball.md`](../runbooks/openfootball.md) step by
step, on a throwaway database (owner decisions N13 and N14). Docker was not available in
the agent's cloud sandbox, so the CLI and the API ran straight from a worktree at `staging`
(`ec69132`) with `uv`, against a disposable PostgreSQL 16 cluster and Redis:

```bash
admin source register --slug openfootball-football-json ... --actor owner:sthefanoc
# ["pending",[]]
admin source review --source openfootball-football-json --status approved --uses all ...
# ["approved",6]
admin ingest backfill --source openfootball-football-json --http \
  --pin d2e7f3a19cc33c927bc094a6206e6251475cfa20 --season-ref 2025/br.1 --actor owner:sthefanoc
# exit 1: {"code":"SOURCE_ERROR"}, provider_code SOURCE_UNAVAILABLE, requests 1
```

## Why it failed

The sandbox sends all outbound HTTPS through an intercepting proxy with its own
certificate authority. Command-line tools there are configured to trust that authority
(`CURL_CA_BUNDLE`, `SSL_CERT_FILE`), which is why an earlier `curl` probe of the host
returned a redirect and looked like a green light.

The ingestion HTTP harness is built differently on purpose (ADR-028):

```python
httpx.AsyncClient(
    follow_redirects=False,
    trust_env=False,  # no proxy variables, no CA overrides, no .netrc
    ...
)
```

It verifies certificates against certifi only. A certificate minted by an intercepting
proxy is not a GitHub certificate, so the TLS handshake was refused before any byte of the
response arrived. For a harness that will one day carry API keys, refusing a
man-in-the-middle is exactly the right reflex, so no code changes.

## What still got verified

The rest of the runbook ran on the same database and behaved as designed:

| Check | Result |
|---|---|
| Attribution in `GET /api/v1/sources` | shown |
| Second run the same day | `FETCH_TOO_SOON`, 0 requests, no new run |
| Takedown drill | rejected, purged (0 / 0), `withhold`, source hidden, new fetch refused |
| Database discarded | yes |

A failed real run counts for the daily limit, and the runbook says not to retry, so the
orchestrator stopped there.

## What comes next

The runbook now states the missing precondition: direct HTTPS with no TLS interception,
and a warning that a `curl` check does not prove it. The next attempt runs on the owner's
machine or on a deployed environment; its evidence completes the table in
`docs/development-progress.md`, and then task 03.8 closes.
