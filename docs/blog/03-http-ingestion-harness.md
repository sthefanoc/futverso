---
title: "An HTTP ingestion harness that never touches the network in tests"
slug: http-ingestion-harness
date: 2026-12-25
tags: [python, httpx, asyncio, testing, data-pipelines, football]
summary: "How Futverso fetches football data over HTTP before it has any real source: one sequential httpx client with a deadline, full-jitter retries and Retry-After, a request budget, a size cap and a host allow-list; fixed error codes that feed the job retries; a fictional feed served in process; and tests that use a fake clock and a seeded RNG instead of sleeping. Fictional data only."
status: draft
---

# An HTTP ingestion harness that never touches the network in tests

## Context

Futverso ingests match data through a provider contract (`FootballProvider`): list the
competitions, list a competition's seasons, and fetch a season's matches one page at a
time. Until now the only provider read a local CSV of fictional matches. A real source
will arrive later, once the project owner has decided which sources the licence allows
(the "G1" gate). Task 03.7a builds the part that does not depend on that decision: the
HTTP plumbing every real provider will share.

The constraints were strict:

- **No real host, ever.** No test, CI job or smoke step may contact the internet. The
  harness is exercised against a fictional feed on an RFC 2606 `.example` name.
- **Retries that are polite and bounded.** The spec asks for exponential retries with
  jitter for network errors, 429 and 5xx, honouring `Retry-After`, and no endless retries
  on 401, 403 or an invalid schema.
- **Credentials and URLs never leak.** Not in logs, not in error messages, not in `repr`.

## One client, one request at a time

`HttpFetcher` wraps a single `httpx.AsyncClient`:

```python
self._client = httpx.AsyncClient(
    base_url=policy.base_url,
    timeout=httpx.Timeout(policy.timeout_s),
    follow_redirects=False,
    trust_env=False,  # no proxy variables or .netrc: the key cannot leak to a proxy
    transport=transport,
    headers={"Accept": "application/json", "User-Agent": USER_AGENT},
)
```

Two flags matter more than they look. `follow_redirects=False` means a 3xx can never send
the request (and its API key header) to another host; it becomes `UNEXPECTED_REDIRECT`.
`trust_env=False` means `HTTPS_PROXY` and `.netrc` are ignored, so a stray environment
variable cannot route the key through a proxy.

Requests are strictly sequential. Paging is cursor-based, so each page needs the previous
one's cursor anyway, and "one request in flight" is the simplest honest answer to the
spec's "configured maximum concurrency". A minimum spacing between requests and a request
budget per provider instance complete the politeness rules.

## The allow-list comes first

Before anything is sent, the request is checked against the policy:

```python
request = self._client.build_request("GET", path, params=params, headers=headers)
schemes = {"https", "http"} if self._policy.allow_http else {"https"}
if request.url.scheme not in schemes or request.url.host not in self._policy.allowed_hosts:
    raise HostNotAllowedError("The request's host is not allowed.")
```

The hosts come from `INGEST_HTTP_ALLOWED_HOSTS`, and the settings refuse anything but
`.example` names until the licence gate:

```python
_EXAMPLE_HOST_RE = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.){0,8}example$")
```

`api.some-real-provider.org` fails at startup with a fixed message that does not repeat the
value. The base URL must use a listed host, without credentials, query or fragment, and
plain `http` is only accepted in the `local` and `test` environments (the fictional feed
has no TLS).

## Retries: full jitter, Retry-After and a cap

The loop is short:

```python
for attempt in range(1, self._policy.max_attempts + 1):
    try:
        return await self._attempt(request)
    except _RetryableError as retry:
        if attempt == self._policy.max_attempts:
            raise retry.error from None
        wait = retry.wait_s
        if wait is None:  # full jitter: uniform(0, min(cap, 2^(n-1)))
            cap = min(self._policy.max_retry_wait_s, 2.0 ** (attempt - 1))
            wait = self._rng.uniform(0, cap)
        await self._sleep(wait)
```

Only 408, 429, 5xx, timeouts and transport errors raise `_RetryableError`. Everything else
(401, 403, 404, other 4xx, a redirect, an oversized body, a non-JSON body) fails at once.

"Full jitter" picks a wait uniformly between zero and the exponential ceiling. It spreads
retries from many clients better than a fixed backoff plus a little noise.

When a 429 or 503 carries `Retry-After`, the source has told us exactly how long to wait,
so its value replaces the jitter. Both forms are accepted:

```python
def parse_retry_after(value: str | None, now: datetime) -> float | None:
    if value is None:
        return None
    value = value.strip()
    if value.isascii() and value.isdigit():
        seconds = int(value)
        return float(seconds) if seconds <= MAX_RETRY_AFTER_SECONDS else None
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        return None
    return max(0.0, (when - now).total_seconds())
```

An invalid value is ignored and the jitter is used. A value longer than the in-process cap
(30 s by default) is not waited for: the error is raised at once, still retryable, with
`retry_after_s` attached. Holding a worker for an hour inside one HTTP call would be the
wrong place to wait.

## Handing Retry-After to the job

The scheduled job (task 03.6) already retries transient failures with a deterministic
backoff of 30, 60, 120 seconds, capped at 600. The provider's `retry_after_s` now travels
through `IngestionSourceError` into the job's classification, and the countdown becomes:

```python
def retry_countdown(attempt: int, retry_after_s: float | None = None) -> int:
    wait = max(backoff_seconds(attempt), math.ceil(retry_after_s or 0))
    return min(MAX_BACKOFF_SECONDS, wait)
```

A source that asks for five minutes gets five minutes. One that asks for two hours still
gets ten minutes at most, which keeps the countdown below the broker's one-hour visibility
timeout. The job backoff itself stays free of jitter: randomness lives in one place.

## Every attempt has a deadline and a size cap

httpx timeouts apply per operation (connect, read, write, pool). A server that sends one
byte every few seconds never trips them, so each attempt also runs under a total deadline:

```python
async with asyncio.timeout(self._policy.deadline_s):
    response = await self._client.send(request, stream=True)
    try:
        self._check_status(response)
        body = await self._read(response)
    finally:
        await response.aclose()
```

The body is streamed. A declared `Content-Length` above the cap is refused before reading,
and the decoded bytes are counted as they arrive, so a small gzip that inflates into
gigabytes is cut off too:

```python
async for chunk in response.aiter_bytes():  # decoded: compressed bombs are capped too
    body += chunk
    if len(body) > cap:
        raise ResponseTooLargeError("The response is too large.")
```

## Fixed error codes

Every failure is a `ProviderError` subclass with a fixed code, a `retryable` flag and a
fixed text:

| Condition | Code | Retryable |
|---|---|---|
| Host or scheme not allowed | `HOST_NOT_ALLOWED` | no |
| HTTP settings missing | `HTTP_NOT_CONFIGURED` | no |
| 3xx | `UNEXPECTED_REDIRECT` | no |
| 401, 403 | `SOURCE_UNAUTHORIZED` | no |
| 404 | `SOURCE_NOT_FOUND` | no |
| Other 4xx | `SOURCE_REJECTED_REQUEST` | no |
| 408, 5xx, transport error | `SOURCE_UNAVAILABLE` | yes |
| Timeout or deadline | `SOURCE_TIMEOUT` | yes |
| 429 | `SOURCE_RATE_LIMITED` | yes |
| Body over the cap | `RESPONSE_TOO_LARGE` | no |
| Budget spent | `REQUEST_BUDGET_EXHAUSTED` | no |
| Not JSON or wrong shape | `INVALID_SCHEMA` | no |

The job classification needs no change: a retryable provider error retries, anything else
is dead-lettered with its code.

## Nothing leaks

httpx exception messages contain the URL, and httpx logs every request URL at INFO. So:

- every httpx exception is caught and replaced by a fixed-text error, raised `from None`;
- `configure_logging` sets the `httpx` and `httpcore` loggers to WARNING;
- the API key is a `SecretStr`, added as a header per request and never put in a URL;
- the base URL and the hosts are excluded from the `repr` of the settings and the policy.

A test runs requests with the root logger at DEBUG and checks that neither the host nor
the key appears in the JSON log stream or the captured records. With the logger change
reverted, it fails.

## Same row, same checksum

The fictional feed (`futverso.seed.fictional_feed`) is a small FastAPI app that serves the
packaged demo CSVs as JSON pages. Each match item is an object keyed exactly by the CSV
header. `FictionalHttpProvider` checks the item's shape and then calls the CSV provider's
row helpers, made public for this:

```python
row = _row(item)  # exact keys, string or null values; "" reads as missing, like the CSV
if isinstance(row, list):
    rejected.append(rejected_row(record_ref, row))
    continue
match = row_to_match(row)
```

Because both providers build the DTO with the same code, a row produces the same
normalised payload, and so the same staging checksum, whether it came from a file or over
HTTP. A test pages through both providers over the same packaged season and compares the
checksums one by one: a CSV sync followed by an HTTP sync of the same rows stages nothing
new.

## Tests without sockets or sleeps

The test suite runs with `pytest-socket`, so any real connection fails the build. Two
httpx transports make that painless:

- `httpx.MockTransport(handler)` calls a function for each request. The tests script
  replies (`503`, then `200`), or raise `httpx.ConnectError`, and count the calls.
- `httpx.ASGITransport(app)` sends requests straight into the fictional feed app, in
  process.

Time is injected too. A fake clock records each requested wait instead of sleeping:

```python
class FakeClock:
    def __init__(self) -> None:
        self.monotonic = 100.0
        self.waits: list[float] = []

    def clock(self) -> float:
        return self.monotonic

    def now(self) -> datetime:
        return START + timedelta(seconds=self.monotonic - 100.0)

    async def sleep(self, seconds: float) -> None:
        self.waits.append(seconds)
        self.monotonic += seconds
```

With `random.Random(7)` as the RNG, the jitter is exact, so a test can say "two retries
waited exactly these two values":

```python
async def test_retries_are_bounded_and_the_last_error_is_retryable() -> None:
    script = Script(status(500), status(502), status(503))
    result, clock = await run(script)
    assert (result.code, result.retryable, result.retry_after_s) == (
        "SOURCE_UNAVAILABLE", True, None,
    )
    assert len(script.requests) == 3
    assert clock.waits == JITTER
```

The deadline test uses an async handler that waits on an `asyncio.Event` that is never
set, with `deadline_s=0`: the timeout fires at the first suspension point, without relying
on any real time passing.

## The licence gate stays closed

The harness is ready for a real source, but nothing here lets one in. The settings accept
only `.example` hosts, the run service still refuses non-synthetic sources, and the
scheduled task still builds only the CSV provider. Opening the gate is a separate,
explicit step: an ADR amendment in task 03.8, for one approved host.

## What comes next

Task 03.7b adds `ingest backfill`: walk a competition's seasons and pages over this
harness, resume a failed season from its committed cursor, preview with `--dry-run`, and
prove in the Compose smoke test, against the fictional feed running as its own service,
that a backfill never publishes.
