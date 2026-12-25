"""The HTTP harness every HTTP provider fetches through (ADR-028).

One request in flight per fetcher, spaced by ``min_interval_s`` and counted against a
request budget. Each attempt runs under a total deadline and a response size cap; 408,
429, 5xx, timeouts and transport errors are retried with full jitter or the source's
``Retry-After``. Only allow-listed hosts are reached, redirects are never followed and
proxy environment variables are ignored; a policy may also pin a path prefix, checked
before any send. The API key travels in a header only. The accepted media types and the
User-Agent are per policy (``text/plain`` is still parsed as strict JSON). Every
failure becomes a ``ProviderError`` with a fixed code and text: httpx messages contain
URLs, so none of them is ever kept. Randomness, clocks and sleeping are injected, so
tests never wait. Imports neither SQLAlchemy nor Celery.
"""

import asyncio
import json
import random
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from functools import partial
from typing import ClassVar, Self

import httpx
from pydantic import SecretStr

from futverso.core.config import PLAIN_HTTP_ENVS, Settings
from futverso.modules.ingestion.contract import (
    ProviderError,
    ProviderSchemaError,
    ProviderUnavailableError,
)

USER_AGENT = "futverso-ingestion"
JSON_ONLY = frozenset({"application/json"})
MAX_RETRY_AFTER_SECONDS = 86_400
_UTC_NOW = partial(datetime.now, UTC)


class HttpProviderNotConfiguredError(ProviderError):
    code: ClassVar[str] = "HTTP_NOT_CONFIGURED"


class HostNotAllowedError(ProviderError):
    code: ClassVar[str] = "HOST_NOT_ALLOWED"


class UnexpectedRedirectError(ProviderError):
    code: ClassVar[str] = "UNEXPECTED_REDIRECT"


class SourceUnauthorizedError(ProviderError):
    code: ClassVar[str] = "SOURCE_UNAUTHORIZED"


class SourceNotFoundError(ProviderError):
    code: ClassVar[str] = "SOURCE_NOT_FOUND"


class SourceRejectedRequestError(ProviderError):
    code: ClassVar[str] = "SOURCE_REJECTED_REQUEST"


class SourceTimeoutError(ProviderError):
    code: ClassVar[str] = "SOURCE_TIMEOUT"
    retryable: ClassVar[bool] = True


class SourceRateLimitedError(ProviderError):
    code: ClassVar[str] = "SOURCE_RATE_LIMITED"
    retryable: ClassVar[bool] = True


class ResponseTooLargeError(ProviderError):
    code: ClassVar[str] = "RESPONSE_TOO_LARGE"


class RequestBudgetExhaustedError(ProviderError):
    code: ClassVar[str] = "REQUEST_BUDGET_EXHAUSTED"


@dataclass(frozen=True, slots=True)
class HttpPolicy:
    """What one fetcher may do. ``base_url`` and the hosts are kept out of ``repr``."""

    base_url: httpx.URL = field(repr=False)
    allowed_hosts: frozenset[str] = field(repr=False)
    allow_http: bool = False
    timeout_s: float = 10.0
    deadline_s: float = 30.0
    max_attempts: int = 3
    max_retry_wait_s: float = 30.0
    min_interval_s: float = 1.0
    max_requests: int = 500
    max_response_bytes: int = 5 * 1024 * 1024
    api_key: SecretStr | None = None
    api_key_header: str = "X-Api-Key"
    allowed_path_prefix: str | None = field(default=None, repr=False)
    accepted_media_types: frozenset[str] = JSON_ONLY
    user_agent: str = USER_AGENT


def http_policy(settings: Settings) -> HttpPolicy:
    """The policy of the ``INGEST_HTTP_*`` settings (validated when they load)."""
    if settings.INGEST_HTTP_BASE_URL is None or not settings.INGEST_HTTP_ALLOWED_HOSTS:
        raise HttpProviderNotConfiguredError("The HTTP provider is not configured.")
    timeout = settings.INGEST_HTTP_TIMEOUT_SECONDS
    return HttpPolicy(
        base_url=httpx.URL(settings.INGEST_HTTP_BASE_URL),
        allowed_hosts=frozenset(settings.INGEST_HTTP_ALLOWED_HOSTS),
        allow_http=settings.APP_ENV in PLAIN_HTTP_ENVS,
        timeout_s=timeout,
        deadline_s=3 * timeout,
        max_attempts=settings.INGEST_HTTP_MAX_ATTEMPTS,
        max_retry_wait_s=settings.INGEST_HTTP_MAX_RETRY_WAIT_SECONDS,
        min_interval_s=settings.INGEST_HTTP_MIN_INTERVAL_SECONDS,
        max_requests=settings.INGEST_HTTP_MAX_REQUESTS,
        max_response_bytes=settings.INGEST_HTTP_MAX_RESPONSE_BYTES,
        api_key=settings.INGEST_HTTP_API_KEY,
        api_key_header=settings.INGEST_HTTP_API_KEY_HEADER,
    )


def parse_retry_after(value: str | None, now: datetime) -> float | None:
    """Seconds to wait from a ``Retry-After`` header (delta-seconds or an HTTP-date), or
    ``None`` when it is absent or invalid (the jitter is used instead)."""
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


class _RetryableError(Exception):
    """An attempt failed transiently: ``error`` is raised if no attempt is left."""

    def __init__(self, error: ProviderError, wait_s: float | None = None) -> None:
        super().__init__(error.code)
        self.error = error
        self.wait_s = wait_s


class HttpFetcher:
    """Sequential JSON GETs under an ``HttpPolicy``; an async context manager.

    Not safe for concurrent ``get_json`` calls: spacing and the budget assume one request
    in flight (ADR-028, D14). Fetch pages one after another."""

    def __init__(
        self,
        policy: HttpPolicy,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        rng: random.Random | None = None,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = _UTC_NOW,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._policy = policy
        self._rng = rng or random.Random()  # noqa: S311 - retry jitter, not cryptography
        self._clock, self._now, self._sleep = clock, now, sleep
        self._last_sent: float | None = None
        self.requests_sent = 0
        self._client = httpx.AsyncClient(
            base_url=policy.base_url,
            timeout=httpx.Timeout(policy.timeout_s),
            follow_redirects=False,
            trust_env=False,  # no proxy variables or .netrc: the key cannot leak to a proxy
            transport=transport,
            headers={
                "Accept": ", ".join(sorted(policy.accepted_media_types)),
                "User-Agent": policy.user_agent,
            },
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def get_json(
        self, path: str, params: Mapping[str, str | int] | None = None
    ) -> dict[str, object]:
        """GET ``path`` (relative to the base URL) and return its JSON object."""
        headers: dict[str, str] = {}
        if self._policy.api_key is not None:
            headers[self._policy.api_key_header] = self._policy.api_key.get_secret_value()
        try:
            request = self._client.build_request("GET", path, params=params, headers=headers)
        except (httpx.InvalidURL, httpx.UnsupportedProtocol):  # messages can hold the URL
            raise HostNotAllowedError("The request's URL is not allowed.") from None
        schemes = {"https", "http"} if self._policy.allow_http else {"https"}
        if request.url.scheme not in schemes or request.url.host not in self._policy.allowed_hosts:
            raise HostNotAllowedError("The request's host is not allowed.")
        prefix = self._policy.allowed_path_prefix
        path = request.url.path
        if prefix is not None and (
            not path.startswith(prefix)
            or request.url.port is not None
            or {".", ".."} & set(path.split("/"))
        ):
            raise HostNotAllowedError("The request's path is not allowed.")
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
        raise AssertionError("unreachable")  # pragma: no cover - max_attempts >= 1

    async def _attempt(self, request: httpx.Request) -> dict[str, object]:
        if self.requests_sent >= self._policy.max_requests:
            raise RequestBudgetExhaustedError("The request budget is spent.")
        if self._last_sent is not None:
            wait = self._last_sent + self._policy.min_interval_s - self._clock()
            if wait > 0:
                await self._sleep(wait)
        self.requests_sent += 1
        self._last_sent = self._clock()
        try:
            async with asyncio.timeout(self._policy.deadline_s):
                response = await self._client.send(request, stream=True)
                try:
                    self._check_status(response)
                    body = await self._read(response)
                finally:
                    await response.aclose()
        except (TimeoutError, httpx.TimeoutException):
            error = SourceTimeoutError("The source did not answer in time.")
            raise _RetryableError(error) from None
        except httpx.DecodingError:  # a body the source encoded wrongly: not transient
            raise ProviderSchemaError("The response cannot be decoded.") from None
        except httpx.HTTPError:
            error = ProviderUnavailableError("The source cannot be reached.")
            raise _RetryableError(error) from None
        return _parse(response, body, self._policy.accepted_media_types)

    def _check_status(self, response: httpx.Response) -> None:
        status = response.status_code
        if status in {429, 503}:
            retry_after = parse_retry_after(response.headers.get("Retry-After"), self._now())
            error: ProviderError = (
                SourceRateLimitedError(
                    "The source is rate limiting requests.", retry_after_s=retry_after
                )
                if status == 429
                else ProviderUnavailableError(
                    "The source is unavailable.", retry_after_s=retry_after
                )
            )
            if retry_after is not None and retry_after > self._policy.max_retry_wait_s:
                raise error  # too long to wait here: the job retries later (ADR-028)
            raise _RetryableError(error, retry_after)
        if status == 408 or status >= 500:
            raise _RetryableError(ProviderUnavailableError("The source is unavailable."))
        if 300 <= status < 400:
            raise UnexpectedRedirectError("The source answered with a redirect.")
        if status in {401, 403}:
            raise SourceUnauthorizedError("The source refused the credentials.")
        if status == 404:
            raise SourceNotFoundError("The source has no such resource.")
        if not 200 <= status < 300:
            raise SourceRejectedRequestError("The source rejected the request.")

    async def _read(self, response: httpx.Response) -> bytes:
        cap = self._policy.max_response_bytes
        length = response.headers.get("Content-Length", "")
        if length.isascii() and length.isdigit() and int(length) > cap:
            raise ResponseTooLargeError("The response is too large.")
        body = bytearray()
        async for chunk in response.aiter_bytes():  # decoded: compressed bombs are capped too
            body += chunk
            if len(body) > cap:
                raise ResponseTooLargeError("The response is too large.")
        return bytes(body)


def _parse(
    response: httpx.Response, body: bytes, accepted: frozenset[str] = JSON_ONLY
) -> dict[str, object]:
    media_type = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
    if media_type not in accepted:
        raise ProviderSchemaError("The response is not JSON.")
    try:
        data: object = json.loads(body)
    except (ValueError, RecursionError):
        raise ProviderSchemaError("The response is not valid JSON.") from None
    if not isinstance(data, dict):
        raise ProviderSchemaError("The response is not a JSON object.")
    return data  # pyright: ignore[reportUnknownVariableType]
