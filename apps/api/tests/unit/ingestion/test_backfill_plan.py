"""Which seasons a backfill walks (ADR-028), without a database or a socket."""

import httpx
import pytest

from futverso.modules.ingestion.backfill import plan_seasons
from futverso.modules.ingestion.errors import IngestionSourceError, IngestionValidationError
from futverso.modules.ingestion.feeds import DEFAULT_FEED_DIR
from futverso.modules.ingestion.fictional_http import FictionalHttpProvider
from futverso.modules.ingestion.http_client import HttpFetcher, HttpPolicy
from futverso.modules.ingestion.synthetic_csv import SyntheticCsvProvider

CSV = SyntheticCsvProvider(DEFAULT_FEED_DIR / "futverso-demo-feed-2033.csv", source_slug="feed")


async def test_discovery_keeps_the_provider_order_and_filters_to_the_given_refs() -> None:
    assert await plan_seasons(CSV, "liga-ficticia-demo", []) == ["2033"]
    assert await plan_seasons(CSV, "liga-ficticia-demo", ["2033"]) == ["2033"]
    assert await plan_seasons(CSV, None, ["2033", "2031"]) == ["2033", "2031"]


@pytest.mark.parametrize(
    ("competition", "refs"),
    [
        (None, []),
        (None, ["2033", "2033"]),
        (None, [f"s{n}" for n in range(101)]),
        ("liga-ficticia-demo", ["1999"]),
    ],
)
async def test_bad_season_lists_are_refused(competition: str | None, refs: list[str]) -> None:
    with pytest.raises(IngestionValidationError):
        await plan_seasons(CSV, competition, refs)


async def test_a_failed_discovery_is_a_source_error_with_its_flags() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(429, headers={"Retry-After": "120"})

    policy = HttpPolicy(
        base_url=httpx.URL("https://feed.futverso.example/v1"),
        allowed_hosts=frozenset({"feed.futverso.example"}),
    )
    fetcher = HttpFetcher(policy, transport=httpx.MockTransport(handler))
    async with FictionalHttpProvider(fetcher, source_slug="feed") as provider:
        with pytest.raises(IngestionSourceError) as caught:
            await plan_seasons(provider, "liga-ficticia-demo", [])
    error = caught.value
    assert (error.code, error.provider_code, error.retryable, error.retry_after_s) == (
        "SOURCE_ERROR", "SOURCE_RATE_LIMITED", True, 120.0,
    )  # fmt: skip
    assert fetcher.requests_sent == 1  # longer than the cap: raised without waiting
