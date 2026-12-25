"""``FictionalHttpProvider`` over the in-process fictional feed (``httpx.ASGITransport``) or
scripted ``MockTransport`` pages: no socket, no real time."""

import random
from typing import Any

import httpx
import pytest

from futverso.modules.ingestion.contract import Feature, FieldError, ProviderError, StagedItem
from futverso.modules.ingestion.feeds import DEFAULT_FEED_DIR
from futverso.modules.ingestion.fictional_http import FictionalHttpProvider
from futverso.modules.ingestion.http_client import HttpFetcher, HttpPolicy
from futverso.modules.ingestion.synthetic_csv import HEADER, SyntheticCsvProvider
from futverso.modules.provenance.public import payload_checksum
from futverso.seed.fictional_feed import create_app, load_rows

HOST = "feed.futverso.example"
POLICY = HttpPolicy(
    base_url=httpx.URL(f"http://{HOST}/v1"), allowed_hosts=frozenset({HOST}), allow_http=True,
    min_interval_s=0,
)  # fmt: skip
SLUG = "futverso-demo"


async def _no_sleep(seconds: float) -> None:
    del seconds


def provider(transport: httpx.AsyncBaseTransport, page_size: int = 200) -> FictionalHttpProvider:
    fetcher = HttpFetcher(POLICY, transport=transport, rng=random.Random(7), sleep=_no_sleep)  # noqa: S311
    return FictionalHttpProvider(fetcher, source_slug=SLUG, page_size=page_size)


def feed() -> httpx.ASGITransport:
    return httpx.ASGITransport(app=create_app(app_env="test", api_key=""))


def scripted(body: dict[str, Any]) -> httpx.MockTransport:
    return httpx.MockTransport(lambda request: httpx.Response(200, json=body))


async def _all(source: Any, season: str) -> list[StagedItem]:
    items: list[StagedItem] = []
    cursor: str | None = None
    while True:
        page = await source.fetch_matches(season, cursor, None)
        assert page.rejected == []
        items.extend(page.items)
        if (cursor := page.next_cursor) is None:
            return items


def test_construction_is_validated() -> None:
    with pytest.raises(ValueError, match="slug"):
        FictionalHttpProvider(HttpFetcher(POLICY), source_slug="Not A Slug")
    with pytest.raises(ValueError, match="page size"):
        FictionalHttpProvider(HttpFetcher(POLICY), source_slug=SLUG, page_size=501)


async def test_competitions_and_seasons() -> None:
    async with provider(feed()) as source:
        assert source.source_slug == SLUG
        coverage = source.capabilities()
        assert coverage.features == {Feature.FIXTURES, Feature.SCORES}
        assert (coverage.supports_updated_since, coverage.max_page_size) == (False, 500)
        (competition,) = await source.list_competitions()
        assert (competition.external_id, competition.name) == ("liga-ficticia-demo",) * 2
        seasons = await source.list_seasons("liga-ficticia-demo")
        assert [(s.external_id, s.competition_ref, s.label) for s in seasons] == [
            ("2032", "liga-ficticia-demo", "2032"), ("2033", "liga-ficticia-demo", "2033"),
        ]  # fmt: skip
        assert source.requests_sent == 2


@pytest.mark.parametrize(("season", "page_size"), [("2032", 4), ("2033", 3), ("2033", 200)])
async def test_pages_match_the_csv_provider_checksum_for_checksum(
    season: str, page_size: int
) -> None:
    """The cross-provider idempotency proof: same DTOs, so the same staging checksums."""
    csv = SyntheticCsvProvider(
        DEFAULT_FEED_DIR / f"futverso-demo-feed-{season}.csv", source_slug=SLUG
    )
    expected = await _all(csv, season)
    async with provider(feed(), page_size) as source:
        items = await _all(source, season)
        assert source.requests_sent == -(-len(expected) // page_size)
    assert [item.match for item in items] == [item.match for item in expected]
    assert [_checksum(i) for i in items] == [_checksum(i) for i in expected]
    assert [item.raw.payload for item in items] == [item.raw.payload for item in expected]
    assert items[0].raw.line == 1


def _checksum(item: StagedItem) -> str:
    return payload_checksum(item.match.model_dump(mode="json"))


def _item(**changes: Any) -> dict[str, Any]:
    row: dict[str, Any] = dict(load_rows()[0])
    row.update(changes)
    return row


async def test_bad_items_become_rejected_rows_without_values() -> None:
    missing = _item()
    del missing["status"]
    items = [
        _item(), missing, {**_item(), "zz-marker-extra": "x"}, _item(home_goals=2),
        _item(status="ZZ-MARKER"), _item(home_goals=None), _item(season_ref="2099"),
        _item(venue_ref="v" * 4097), "zz-marker", _item(external_id=""),
    ]  # fmt: skip
    async with provider(scripted({"items": items, "next_cursor": None})) as source:
        page = await source.fetch_matches("2032", "v1:4", None)
    assert len(page.items) == 1
    assert [(row.record_ref, row.code.value) for row in page.rejected] == [
        (f"item:v1:4:{index}", "INVALID_RECORD") for index in range(1, 10)
    ]
    assert [row.fields for row in page.rejected] == [
        (FieldError("status", "missing"),),
        (FieldError("item", "extra_forbidden"),),
        (FieldError("home_goals", "string_type"),),
        (FieldError("status", "unknown_status"),),
        (FieldError("regular", "score_incomplete"),),
        (FieldError("season_ref", "mismatch"),),
        (FieldError("venue_ref", "string_too_long"),),
        (FieldError("item", "dict_type"),),
        (FieldError("external_id", "string_type"),),  # "" reads as missing, like the CSV
    ]
    assert "zz-marker" not in repr(page.rejected).lower()


@pytest.mark.parametrize(
    ("body", "cursor", "code"),
    [
        ({"items": [_item()] * 3}, None, "INVALID_SCHEMA"),  # more than page_size
        ({"items": {}}, None, "INVALID_SCHEMA"),
        ({"items": [], "next_cursor": "v1:01"}, None, "INVALID_SCHEMA"),
        ({"items": [], "next_cursor": 5}, None, "INVALID_SCHEMA"),
        ({"items": [], "next_cursor": "https://x.example/@"}, None, "INVALID_SCHEMA"),
        ({"items": []}, "v1:-1", "INVALID_CURSOR"),
        ({"items": []}, "v1:0 ", "INVALID_CURSOR"),
    ],
)
async def test_bad_pages_and_cursors(body: dict[str, Any], cursor: str | None, code: str) -> None:
    async with provider(scripted(body), page_size=2) as source:
        with pytest.raises(ProviderError) as caught:
            await source.fetch_matches("2032", cursor, None)
    assert caught.value.code == code


@pytest.mark.parametrize(
    "body",
    [{"items": [{"id": "x"}]}, {"items": ["x"]}, {"items": [{"id": " x", "name": "x"}]}],
)
async def test_bad_competitions_are_schema_errors(body: dict[str, Any]) -> None:
    async with provider(scripted(body)) as source:
        with pytest.raises(ProviderError) as caught:
            await source.list_competitions()
    assert caught.value.code == "INVALID_SCHEMA"
    assert " x" not in str(caught.value)


async def test_refs_are_one_path_segment() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"items": []})

    async with provider(httpx.MockTransport(handler)) as source:
        await source.list_seasons("a/b c")
        await source.fetch_matches("2032/x", "v1:2", None)
    assert [r.url.raw_path for r in seen] == [
        b"/v1/competitions/a%2Fb%20c/seasons",
        b"/v1/seasons/2032%2Fx/matches?page_size=200&cursor=v1%3A2",
    ]


async def test_unknown_season_is_not_found_and_async_with_closes_the_client() -> None:
    source = provider(feed())
    async with source:
        with pytest.raises(ProviderError) as caught:
            await source.fetch_matches("2099", None, None)
        assert caught.value.code == "SOURCE_NOT_FOUND"
    fetcher = source._fetcher  # pyright: ignore[reportPrivateUsage]
    assert fetcher._client.is_closed  # pyright: ignore[reportPrivateUsage]


def test_the_header_is_the_csv_header() -> None:
    assert tuple(load_rows()[0]) == HEADER
