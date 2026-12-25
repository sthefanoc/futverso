"""The HTTP harness against scripted ``httpx.MockTransport`` handlers: no socket, no real
time (a fake clock records every wait) and a seeded RNG, so the jitter is exact."""

import asyncio
import io
import logging
import random
from collections.abc import AsyncIterator, Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from futverso.core.logging import configure_logging
from futverso.modules.ingestion.contract import ProviderError
from futverso.modules.ingestion.http_client import (
    HttpFetcher,
    HttpPolicy,
    HttpProviderNotConfiguredError,
    http_policy,
    parse_retry_after,
)
from tests.conftest import SettingsFactory

HOST = "feed.zz-marker.example"
KEY = "fictional-key"
BASE = f"https://{HOST}/v1"
START = datetime(2032, 4, 3, 12, 0, tzinfo=UTC)
# random.Random(7).uniform(0, 1), then .uniform(0, 2): the first two full-jitter waits.
JITTER = [0.32383276483316237, 0.30169834784900385]
POLICY = HttpPolicy(
    base_url=httpx.URL(BASE),
    allowed_hosts=frozenset({HOST}),
    min_interval_s=0,
    api_key=SecretStr(KEY),
)


class FakeClock:
    """``sleep`` records the wait and moves ``clock`` and ``now`` forward."""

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


Reply = httpx.Response | Exception


class Script:
    """A handler playing ``replies`` in order (the last one repeats); records requests."""

    def __init__(self, *replies: Reply) -> None:
        self.replies = list(replies)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return reply


def ok(body: object = None, **headers: str) -> httpx.Response:
    return httpx.Response(200, json={"items": []} if body is None else body, headers=headers)


def status(code: int, **headers: str) -> httpx.Response:
    return httpx.Response(code, headers=headers, text="zz-marker body")


def fetcher(
    script: Callable[[httpx.Request], Any], clock: FakeClock, policy: HttpPolicy = POLICY
) -> HttpFetcher:
    return HttpFetcher(
        policy, transport=httpx.MockTransport(script), rng=random.Random(7),  # noqa: S311
        clock=clock.clock, now=clock.now, sleep=clock.sleep,
    )  # fmt: skip


async def run(
    script: Script, policy: HttpPolicy = POLICY, path: str = "competitions"
) -> tuple[dict[str, object] | ProviderError, FakeClock]:
    clock = FakeClock()
    async with fetcher(script, clock, policy) as client:
        try:
            return await client.get_json(path, {"page_size": 2}), clock
        except ProviderError as exc:
            return exc, clock


async def test_success_sends_the_headers_and_keeps_the_key_out_of_the_url() -> None:
    script = Script(ok({"items": [1]}))
    result, clock = await run(script)
    assert result == {"items": [1]}
    (request,) = script.requests
    assert str(request.url) == f"{BASE}/competitions?page_size=2"
    assert request.headers["Accept"] == "application/json"
    assert request.headers["User-Agent"] == "futverso-ingestion"
    assert request.headers["X-Api-Key"] == KEY
    assert KEY not in str(request.url)
    assert clock.waits == []


async def test_no_key_header_without_a_key() -> None:
    script = Script(ok())
    await run(script, replace(POLICY, api_key=None))
    assert "X-Api-Key" not in script.requests[0].headers


@pytest.mark.parametrize(
    ("policy", "path"),
    [
        (POLICY, "https://other.example/v1/competitions"),
        (replace(POLICY, base_url=httpx.URL(f"http://{HOST}/v1")), "competitions"),
        (replace(POLICY, allowed_hosts=frozenset({"feed.example"})), "competitions"),
    ],
)
async def test_hosts_and_schemes_outside_the_policy_are_never_sent(
    policy: HttpPolicy, path: str
) -> None:
    script = Script(ok())
    result, _ = await run(script, policy, path)
    assert isinstance(result, ProviderError)
    assert (result.code, result.retryable) == ("HOST_NOT_ALLOWED", False)
    assert script.requests == []


async def test_an_invalid_url_is_refused_with_a_fixed_text() -> None:
    script = Script(ok())
    result, _ = await run(script, path="competitions/\x00zz-marker")
    assert isinstance(result, ProviderError)
    assert (result.code, str(result)) == ("HOST_NOT_ALLOWED", "The request's URL is not allowed.")
    assert script.requests == []


async def test_a_body_that_cannot_be_decoded_is_a_schema_error_not_retried() -> None:
    headers = {"Content-Type": "application/json", "Content-Encoding": "gzip"}
    body = Chunks(b"zz-marker not gzip")
    script = Script(httpx.Response(200, stream=body, headers=headers), ok())
    result, clock = await run(script)
    assert isinstance(result, ProviderError)
    assert (result.code, result.retryable) == ("INVALID_SCHEMA", False)
    assert "zz-marker" not in str(result)
    assert (len(script.requests), clock.waits) == (1, [])


async def test_plain_http_only_when_the_policy_allows_it() -> None:
    policy = replace(POLICY, base_url=httpx.URL(f"http://{HOST}/v1"), allow_http=True)
    result, _ = await run(Script(ok()), policy)
    assert result == {"items": []}


async def test_a_redirect_is_never_followed() -> None:
    script = Script(status(302, Location="https://elsewhere.example/"), ok())
    result, _ = await run(script)
    assert isinstance(result, ProviderError)
    assert result.code == "UNEXPECTED_REDIRECT"
    assert len(script.requests) == 1


async def test_a_5xx_is_retried_with_full_jitter() -> None:
    script = Script(status(503), ok())
    result, clock = await run(script)
    assert result == {"items": []}
    assert len(script.requests) == 2
    assert clock.waits == JITTER[:1]


async def test_retries_are_bounded_and_the_last_error_is_retryable() -> None:
    script = Script(status(500), status(502), status(503))
    result, clock = await run(script)
    assert isinstance(result, ProviderError)
    assert (result.code, result.retryable, result.retry_after_s) == (
        "SOURCE_UNAVAILABLE", True, None,
    )  # fmt: skip
    assert len(script.requests) == 3
    assert clock.waits == JITTER


async def test_the_jitter_is_capped_by_the_retry_wait() -> None:
    result, clock = await run(Script(status(408)), replace(POLICY, max_retry_wait_s=0.1))
    assert isinstance(result, ProviderError)
    assert len(clock.waits) == 2
    assert all(0 <= wait <= 0.1 for wait in clock.waits)


async def test_a_429_waits_its_retry_after_seconds() -> None:
    script = Script(status(429, **{"Retry-After": "2"}), ok())
    result, clock = await run(script)
    assert result == {"items": []}
    assert clock.waits == [2.0]


async def test_a_429_with_an_http_date_uses_the_injected_now() -> None:
    later = format_datetime(START + timedelta(seconds=5), usegmt=True)
    script = Script(status(429, **{"Retry-After": later}), ok())
    result, clock = await run(script)
    assert result == {"items": []}
    assert clock.waits == [5.0]


@pytest.mark.parametrize("code", [429, 503])
async def test_a_retry_after_over_the_cap_is_not_waited_for(code: int) -> None:
    script = Script(status(code, **{"Retry-After": "3600"}), ok())
    result, clock = await run(script)
    assert isinstance(result, ProviderError)
    expected = "SOURCE_RATE_LIMITED" if code == 429 else "SOURCE_UNAVAILABLE"
    assert (result.code, result.retryable, result.retry_after_s) == (expected, True, 3600.0)
    assert len(script.requests) == 1
    assert clock.waits == []


async def test_an_invalid_retry_after_falls_back_to_the_jitter() -> None:
    script = Script(status(429, **{"Retry-After": "soon"}), status(429))
    result, clock = await run(script)
    assert isinstance(result, ProviderError)
    assert (result.code, result.retry_after_s) == ("SOURCE_RATE_LIMITED", None)
    assert clock.waits == JITTER


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (401, "SOURCE_UNAUTHORIZED"),
        (403, "SOURCE_UNAUTHORIZED"),
        (404, "SOURCE_NOT_FOUND"),
        (400, "SOURCE_REJECTED_REQUEST"),
        (409, "SOURCE_REJECTED_REQUEST"),
        (422, "SOURCE_REJECTED_REQUEST"),
        (101, "SOURCE_REJECTED_REQUEST"),
    ],
)
async def test_client_errors_are_never_retried(code: int, expected: str) -> None:
    script = Script(status(code), ok())
    result, clock = await run(script)
    assert isinstance(result, ProviderError)
    assert (result.code, result.retryable) == (expected, False)
    assert len(script.requests) == 1
    assert clock.waits == []


async def test_a_connect_error_is_retried() -> None:
    script = Script(httpx.ConnectError(f"cannot reach {HOST}"), ok())
    result, _ = await run(script)
    assert result == {"items": []}
    assert len(script.requests) == 2


async def test_repeated_timeouts_end_as_a_retryable_timeout() -> None:
    script = Script(httpx.ReadTimeout(f"{BASE} timed out"))
    result, _ = await run(script)
    assert isinstance(result, ProviderError)
    assert (result.code, result.retryable) == ("SOURCE_TIMEOUT", True)
    assert len(script.requests) == 3


async def test_the_total_deadline_cuts_a_stalled_attempt() -> None:
    never = asyncio.Event()
    calls: list[httpx.Request] = []

    async def stalled(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        await never.wait()
        raise AssertionError("unreachable")

    clock = FakeClock()
    policy = replace(POLICY, deadline_s=0, max_attempts=2)
    async with fetcher(stalled, clock, policy) as client:
        with pytest.raises(ProviderError) as caught:
            await client.get_json("competitions")
    assert (caught.value.code, caught.value.retryable) == ("SOURCE_TIMEOUT", True)
    assert len(calls) == 2


class Chunks(httpx.AsyncByteStream):
    def __init__(self, *chunks: bytes) -> None:
        self.chunks = chunks
        self.read = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self.chunks:
            self.read += 1
            yield chunk


async def test_a_declared_oversized_body_is_refused_unread() -> None:
    stream = Chunks(b"{}")
    response = httpx.Response(
        200, stream=stream, headers={"Content-Length": "2048", "Content-Type": "application/json"}
    )
    result, _ = await run(Script(response), replace(POLICY, max_response_bytes=1024))
    assert isinstance(result, ProviderError)
    assert (result.code, result.retryable) == ("RESPONSE_TOO_LARGE", False)
    assert stream.read == 0


async def test_a_streamed_body_over_the_cap_is_aborted() -> None:
    stream = Chunks(b"[" * 600, b"[" * 600, b"]" * 1200)
    response = httpx.Response(200, stream=stream, headers={"Content-Type": "application/json"})
    result, _ = await run(Script(response), replace(POLICY, max_response_bytes=1024))
    assert isinstance(result, ProviderError)
    assert result.code == "RESPONSE_TOO_LARGE"
    assert stream.read == 2


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text='{"items": []}'),
        httpx.Response(200, content=b"{not json", headers={"Content-Type": "application/json"}),
        httpx.Response(200, content=b"\xff", headers={"Content-Type": "application/json"}),
        httpx.Response(200, json=[1, 2]),
    ],
)
async def test_a_body_that_is_not_a_json_object_is_a_schema_error(
    response: httpx.Response,
) -> None:
    result, _ = await run(Script(response))
    assert isinstance(result, ProviderError)
    assert (result.code, result.retryable) == ("INVALID_SCHEMA", False)


async def test_the_budget_counts_retries() -> None:
    script = Script(status(503), ok())
    clock = FakeClock()
    async with fetcher(script, clock, replace(POLICY, max_requests=3)) as client:
        await client.get_json("competitions")
        await client.get_json("competitions")
        assert client.requests_sent == 3
        with pytest.raises(ProviderError) as caught:
            await client.get_json("competitions")
    assert (caught.value.code, caught.value.retryable) == ("REQUEST_BUDGET_EXHAUSTED", False)
    assert len(script.requests) == 3


async def test_requests_are_spaced_by_the_minimum_interval() -> None:
    script = Script(ok())
    clock = FakeClock()
    async with fetcher(script, clock, replace(POLICY, min_interval_s=1.0)) as client:
        await client.get_json("competitions")
        clock.monotonic += 0.25
        await client.get_json("competitions")
        clock.monotonic += 5
        await client.get_json("competitions")
    assert clock.waits == [0.75]


async def test_the_client_ignores_the_environment_and_redirects() -> None:
    async with HttpFetcher(POLICY) as client:
        inner = client._client  # pyright: ignore[reportPrivateUsage]
        assert inner.trust_env is False
        assert inner.follow_redirects is False
        assert inner.timeout == httpx.Timeout(10.0)


@pytest.mark.parametrize(
    "reply",
    [
        status(302),
        status(401),
        status(404),
        status(422),
        status(503),
        status(429, **{"Retry-After": "3600"}),
        httpx.ConnectError(f"cannot connect to {BASE} key={KEY}"),
        httpx.ReadTimeout(f"{BASE} timed out"),
        httpx.Response(200, text=f"{HOST} {KEY}"),
    ],
)
async def test_errors_never_carry_the_host_the_url_or_the_key(reply: Reply) -> None:
    result, _ = await run(Script(reply))
    assert isinstance(result, ProviderError)
    assert result.__cause__ is None
    for text in (str(result), result.detail, repr(result)):
        assert HOST not in text
        assert KEY not in text
        assert "zz-marker" not in text
    assert HOST not in repr(POLICY)
    assert KEY not in repr(POLICY)


@pytest.mark.usefixtures("restore_root_logger")
async def test_logs_never_carry_the_host_the_url_or_the_key(
    caplog: pytest.LogCaptureFixture,
) -> None:
    stream = io.StringIO()
    configure_logging("DEBUG", stream=stream)
    caplog.set_level(logging.DEBUG)
    script = Script(status(503), httpx.ConnectError(f"{BASE} {KEY}"), ok(), status(401))
    await run(script)
    await run(script)
    logged = stream.getvalue() + caplog.text + repr([r.__dict__ for r in caplog.records])
    assert HOST not in logged
    assert KEY not in logged


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        ("0", 0.0),
        (" 120 ", 120.0),
        ("86400", 86400.0),
        ("86401", None),
        ("-1", None),
        ("1.5", None),
        ("soon", None),
        ("١٢", None),  # non-ASCII digits
        (format_datetime(START + timedelta(seconds=30), usegmt=True), 30.0),
        (format_datetime(START - timedelta(seconds=30), usegmt=True), 0.0),
        ("Sat, 03 Apr 2032 12:00:30", None),  # no zone: not an HTTP-date
    ],
)
def test_parse_retry_after(value: str | None, expected: float | None) -> None:
    assert parse_retry_after(value, START) == expected


def test_the_policy_comes_from_the_settings(make_settings: SettingsFactory) -> None:
    with pytest.raises(HttpProviderNotConfiguredError):
        http_policy(make_settings())
    settings = make_settings(
        INGEST_HTTP_BASE_URL=f"http://{HOST}:8080/v1", INGEST_HTTP_ALLOWED_HOSTS=HOST,
        INGEST_HTTP_API_KEY=KEY, INGEST_HTTP_TIMEOUT_SECONDS=4,
    )  # fmt: skip
    policy = http_policy(settings)
    assert (policy.base_url, policy.allowed_hosts) == (httpx.URL(f"http://{HOST}:8080/v1"), {HOST})
    assert (policy.allow_http, policy.timeout_s, policy.deadline_s) == (True, 4, 12)
    assert (policy.max_attempts, policy.max_retry_wait_s, policy.min_interval_s) == (3, 30, 1)
    assert (policy.max_requests, policy.max_response_bytes) == (500, 5 * 1024 * 1024)
    assert policy.api_key is not None
    assert (policy.api_key.get_secret_value(), policy.api_key_header) == (KEY, "X-Api-Key")


async def test_a_policy_sets_the_media_types_and_the_user_agent() -> None:
    """``text/plain`` is accepted only when the policy lists it, and is still strict JSON."""
    policy = replace(
        POLICY,
        accepted_media_types=frozenset({"application/json", "text/plain"}),
        user_agent="futverso-ingestion/dev (+https://futverso.example)",
    )
    plain = httpx.Response(200, text='{"items": [1]}', headers={"Content-Type": "text/plain"})
    script = Script(plain)
    result, _ = await run(script, policy)
    assert result == {"items": [1]}
    headers = script.requests[0].headers
    assert headers["Accept"] == "application/json, text/plain"
    assert headers["User-Agent"] == "futverso-ingestion/dev (+https://futverso.example)"
    for refused, reply in (
        (POLICY, plain),  # the default policy keeps JSON only
        (policy, httpx.Response(200, text="<html>", headers={"Content-Type": "text/html"})),
        (policy, httpx.Response(200, text="{bad", headers={"Content-Type": "text/plain"})),
    ):
        result, _ = await run(Script(reply), refused)
        assert isinstance(result, ProviderError)
        assert result.code == "INVALID_SCHEMA"


PATH_REFUSED = "The request's path is not allowed."


@pytest.mark.parametrize(
    "path",
    [
        "../other/competitions",  # normalised out of the prefix
        "pinned/%2e%2e/competitions",  # a dot segment after decoding
        f"https://{HOST}/v2/competitions",  # the allowed host, another path
        f"https://{HOST}:8443/v1/pinned/competitions",  # another port
    ],
)
async def test_a_path_outside_the_prefix_is_never_sent(path: str) -> None:
    script = Script(ok())
    pinned = replace(POLICY, allowed_path_prefix="/v1/pinned/")
    result, _ = await run(script, pinned, path)
    assert isinstance(result, ProviderError)
    assert (result.code, result.detail) == ("HOST_NOT_ALLOWED", PATH_REFUSED)
    assert script.requests == []
    result, _ = await run(script, pinned, "pinned/x")
    assert result == {"items": []}
