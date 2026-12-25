"""``OpenfootballProvider`` over ``httpx.MockTransport`` serving the recorded fixtures as
``text/plain; charset=utf-8`` (ADR-031). No socket and no real time: the fetcher's clock
and sleep are fakes, and every request is recorded."""

import argparse
import json
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from futverso.cli import ingest
from futverso.modules.ingestion import openfootball
from futverso.modules.ingestion.contract import (
    FieldError,
    IssueCode,
    Page,
    ProviderError,
    StagedItem,
)
from futverso.modules.ingestion.http_client import HttpFetcher
from futverso.modules.ingestion.openfootball import (
    PAYLOAD_KEYS,
    Competition,
    OpenfootballProvider,
    SeasonNotOfferedError,
)
from futverso.modules.ingestion.providers import OPENFOOTBALL_SLUG, pinned_policy, user_agent
from futverso.modules.matches.models import MatchStatus, TimePrecision
from tests.conftest import SettingsFactory

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "ingestion" / "openfootball"
EXCERPT = (FIXTURES / "2025-br.1-excerpt.json").read_bytes()
SHAPES = (FIXTURES / "synthetic-shapes.json").read_bytes()
PIN = "d2e7f3a19cc33c927bc094a6206e6251475cfa20"
PREFIX = f"https://raw.githubusercontent.com/openfootball/football.json/{PIN}/"
FILE_URL = f"{PREFIX}2025/br.1.json"
SEASON = "2025/br.1"
SENTINEL = "SENTINELA"
PLAIN = {"Content-Type": "text/plain; charset=utf-8"}
MIB = 1024 * 1024


class Recorder:
    """Answers every request with ``reply`` and records it."""

    def __init__(self, reply: httpx.Response | None = None) -> None:
        self.reply = reply or httpx.Response(200, content=EXCERPT, headers=PLAIN)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.reply


async def _no_sleep(seconds: float) -> None:
    raise AssertionError(f"unexpected wait of {seconds} s")


def provider(
    make_settings: SettingsFactory, handler: Callable[[httpx.Request], httpx.Response]
) -> OpenfootballProvider:
    policy = pinned_policy(make_settings(), OPENFOOTBALL_SLUG, PIN, seasons=1)
    fetcher = HttpFetcher(
        policy, transport=httpx.MockTransport(handler), clock=lambda: 0.0, sleep=_no_sleep
    )
    return OpenfootballProvider(fetcher, pin=PIN)


async def fetch(
    make_settings: SettingsFactory, reply: httpx.Response | None = None
) -> tuple[Page[StagedItem], Recorder]:
    recorder = Recorder(reply)
    async with provider(make_settings, recorder) as source:
        return await source.fetch_matches(SEASON, None, None), recorder


async def test_one_get_of_the_pinned_file_with_the_policy_headers(
    make_settings: SettingsFactory,
) -> None:
    page, recorder = await fetch(make_settings)
    (request,) = recorder.requests
    assert (request.method, str(request.url)) == ("GET", FILE_URL)
    assert request.headers["Accept"] == "application/json, text/plain"
    assert request.headers["User-Agent"] == (
        "futverso-ingestion/dev (+https://github.com/sthefanoc/futverso)"
    )
    assert "X-Api-Key" not in request.headers
    assert (len(page.items), page.rejected, page.next_cursor) == (8, [], None)


async def test_the_real_excerpt_maps_to_finished_matches(make_settings: SettingsFactory) -> None:
    page, _ = await fetch(make_settings)
    first, second = page.items[0], page.items[1]
    assert first.match.model_dump(mode="json", exclude_none=True) == {
        "external_id": "2025/br.1:São Paulo FC~SC Recife",
        "competition_ref": "br.1",
        "season_ref": SEASON,
        "stage_ref": "league",
        "round_ref": "Matchday 1",
        "home_ref": "São Paulo FC",
        "away_ref": "SC Recife",
        "status": "finished",
        "time_precision": "exact",
        "scheduled_at": "2025-03-29T21:30:00Z",  # 18:30 in São Paulo (UTC-3)
        "local_date": "2025-03-29",
        "regular": {"home": 0, "away": 0},
    }
    assert asdict(second.raw) == {
        "payload": {
            "round": "Matchday 1", "date": "2025-03-29", "time": "18:30",
            "team1": "Cruzeiro EC", "team2": "Mirassol FC",
            "score_ft": "2-1", "score_ht": "2-1", "score_et": None, "score_p": None,
        },
        "reference_uri": FILE_URL,
        "line": 2,
    }  # fmt: skip
    assert {item.match.status for item in page.items} == {MatchStatus.FINISHED}
    palmeiras = page.items[6].match  # 16:00 on 2025-03-30 in São Paulo
    assert palmeiras.scheduled_at == datetime(2025, 3, 30, 19, 0, tzinfo=UTC)
    assert palmeiras.local_date == date(2025, 3, 30)
    assert len({item.match.external_id for item in page.items}) == 8


async def test_the_shapes_fixture(make_settings: SettingsFactory) -> None:
    page, _ = await fetch(make_settings, httpx.Response(200, content=SHAPES, headers=PLAIN))
    by_line = {item.raw.line: item.match for item in page.items}
    assert sorted(by_line) == [1, 2, 3, 4, 8, 10, 11]
    assert by_line[1].model_dump(include={"regular"}) == {"regular": {"home": 2, "away": 1}}
    assert by_line[1].scheduled_at == datetime(2025, 3, 29, 19, 0, tzinfo=UTC)
    assert by_line[2].round_ref == "Matchday 1"  # trimmed
    assert by_line[3].time_precision == TimePrecision.DATE_ONLY
    assert (by_line[3].local_date, by_line[3].scheduled_at) == (date(2025, 3, 30), None)
    assert (by_line[4].status, by_line[4].regular) == (MatchStatus.SCHEDULED, None)
    assert by_line[8].external_id == by_line[1].external_id  # the duplicate pair
    final = by_line[10].model_dump(include={"status", "regular", "extra_time", "penalties"})
    assert final == {
        "status": MatchStatus.FINISHED,
        "regular": {"home": 1, "away": 1},
        "extra_time": {"home": 1, "away": 1},  # et [2, 2] after ft [1, 1]
        "penalties": {"home": 4, "away": 3},
    }
    assert (by_line[11].time_precision, by_line[11].local_date) == (TimePrecision.UNKNOWN, None)
    assert {row.record_ref: row.fields for row in page.rejected} == {
        "item:4": (FieldError("team1", "string_type"),),
        "item:5": (FieldError("date", "date_parsing"),),
        "item:6": (FieldError("score.ft", "missing"),),
        "item:8": (FieldError("item", "dict_type"),),
        "item:11": (FieldError("score", "score_pair"),),
    }
    assert {row.code for row in page.rejected} == {IssueCode.INVALID_RECORD}


async def test_player_and_unknown_fields_never_leave_the_projection(
    make_settings: SettingsFactory,
) -> None:
    page, _ = await fetch(make_settings, httpx.Response(200, content=SHAPES, headers=PLAIN))
    assert {tuple(item.raw.payload) for item in page.items} == {PAYLOAD_KEYS}
    assert page.items[1].raw.payload["score_ht"] == "0-1"
    dumped = json.dumps(
        [
            [item.match.model_dump(mode="json"), asdict(item.raw)] for item in page.items
        ] + [asdict(row) for row in page.rejected],
        ensure_ascii=False,
    )  # fmt: skip
    assert SENTINEL not in dumped
    assert "goals" not in dumped
    assert "ground" not in dumped


@pytest.mark.parametrize(
    ("reply", "code"),
    [
        (httpx.Response(200, text="<p>", headers={"Content-Type": "text/html"}), "INVALID_SCHEMA"),
        (httpx.Response(200, json={"matches": {"a": 1}}), "INVALID_SCHEMA"),
        (httpx.Response(200, json={"rounds": []}), "INVALID_SCHEMA"),
        (httpx.Response(200, json={"matches": [{}] * 501}), "INVALID_SCHEMA"),
        (httpx.Response(200, content=b" " * (2 * MIB + 1), headers=PLAIN), "RESPONSE_TOO_LARGE"),
        (httpx.Response(301, headers={"Location": "https://a.example/"}), "UNEXPECTED_REDIRECT"),
        (httpx.Response(404), "SOURCE_NOT_FOUND"),
        (httpx.Response(429, headers={"Retry-After": "1"}), "SOURCE_RATE_LIMITED"),
        (httpx.Response(503), "SOURCE_UNAVAILABLE"),
    ],
)  # fmt: skip
async def test_failures_are_fixed_codes_after_exactly_one_request(
    make_settings: SettingsFactory, reply: httpx.Response, code: str
) -> None:
    recorder = Recorder(reply)
    async with provider(make_settings, recorder) as source:
        with pytest.raises(ProviderError) as caught:
            await source.fetch_matches(SEASON, None, None)
    assert caught.value.code == code
    assert len(recorder.requests) == 1  # max_attempts = 1: no retry
    assert PIN not in str(caught.value)
    assert "raw.githubusercontent" not in str(caught.value)


@pytest.mark.parametrize("season_ref", ["2024/br.1", "2025/en.1", "2025/br.1/../x", "br.1"])
async def test_a_season_outside_the_registry_is_refused_before_any_request(
    make_settings: SettingsFactory, season_ref: str
) -> None:
    recorder = Recorder()
    async with provider(make_settings, recorder) as source:
        with pytest.raises(SeasonNotOfferedError):
            await source.fetch_matches(season_ref, None, None)
        with pytest.raises(ProviderError, match="no pages"):
            await source.fetch_matches(SEASON, "v1:1", None)
    assert recorder.requests == []


async def test_competitions_and_seasons_come_from_the_registry(
    make_settings: SettingsFactory,
) -> None:
    recorder = Recorder()
    async with provider(make_settings, recorder) as source:
        assert [c.external_id for c in await source.list_competitions()] == ["br.1"]
        seasons = await source.list_seasons("br.1")
        assert [(s.external_id, s.label) for s in seasons] == [(SEASON, "2025")]
        with pytest.raises(SeasonNotOfferedError):
            await source.list_seasons("en.1")
        assert (source.source_slug, source.synthetic, source.requests_sent) == (
            OPENFOOTBALL_SLUG, False, 0,
        )  # fmt: skip
    assert recorder.requests == []


@pytest.mark.parametrize(
    "pin",
    [PIN[:12], PIN.upper(), PIN + "0", "g" * 40, f"{PIN[:39]}/", ""],
)
def test_the_pin_must_be_40_lowercase_hex_characters(
    make_settings: SettingsFactory, pin: str
) -> None:
    with pytest.raises(ValueError, match="invalid pin"):
        pinned_policy(make_settings(), OPENFOOTBALL_SLUG, pin, seasons=1)
    policy = pinned_policy(make_settings(), OPENFOOTBALL_SLUG, PIN, seasons=1)
    with pytest.raises(ValueError, match="invalid pin"):
        OpenfootballProvider(HttpFetcher(policy), pin=pin)
    parser = argparse.ArgumentParser()
    parser.add_argument("--pin", type=ingest._PIN)  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(SystemExit):
        parser.parse_args(["--pin", pin])
    assert parser.parse_args(["--pin", PIN]).pin == PIN


def test_the_pinned_policy(make_settings: SettingsFactory) -> None:
    policy = pinned_policy(make_settings(), OPENFOOTBALL_SLUG, PIN, seasons=1)
    assert str(policy.base_url) == PREFIX
    assert policy.allowed_hosts == {"raw.githubusercontent.com"}
    assert policy.allowed_path_prefix == f"/openfootball/football.json/{PIN}/"
    assert (policy.allow_http, policy.max_attempts, policy.max_requests) == (False, 1, 1)
    assert policy.accepted_media_types == {"application/json", "text/plain"}
    assert policy.api_key is None
    for bad in ({"slug": "futverso-demo"}, {"seasons": 0}, {"seasons": 5}):
        arguments: dict[str, Any] = {"slug": OPENFOOTBALL_SLUG, "seasons": 1, **bad}
        with pytest.raises(ValueError, match=r"not a real source|invalid season count"):
            pinned_policy(make_settings(), arguments["slug"], PIN, seasons=arguments["seasons"])


def test_the_user_agent_names_the_commit(make_settings: SettingsFactory) -> None:
    sha = "0123456789abcdef0123456789abcdef01234567"
    assert user_agent(make_settings(GIT_COMMIT_SHA=sha)) == (
        f"futverso-ingestion/{sha} (+https://github.com/sthefanoc/futverso)"
    )
    assert user_agent(make_settings(GIT_COMMIT_SHA="not a sha")).startswith(
        "futverso-ingestion/dev "
    )


@pytest.mark.parametrize(
    "path",
    [
        "../other/2025/br.1.json",
        "%2e%2e/%2e%2e/x.json",  # dot segments once decoded
        "https://raw.githubusercontent.com/openfootball/football.json/master/2025/br.1.json",
        "https://raw.githubusercontent.com/other/repo/main/x.json",
        "https://github.com/openfootball/football.json",
        "http://raw.githubusercontent.com/openfootball/football.json/" + PIN + "/2025/br.1.json",
    ],
)
async def test_the_fetcher_reaches_nothing_but_the_pinned_prefix(
    make_settings: SettingsFactory, path: str
) -> None:
    recorder = Recorder()
    policy = pinned_policy(make_settings(), OPENFOOTBALL_SLUG, PIN, seasons=1)
    async with HttpFetcher(policy, transport=httpx.MockTransport(recorder)) as fetcher:
        with pytest.raises(ProviderError) as caught:
            await fetcher.get_json(path)
    assert caught.value.code == "HOST_NOT_ALLOWED"
    assert recorder.requests == []


def test_the_ingest_http_settings_stay_example_only(make_settings: SettingsFactory) -> None:
    """ADR-028 D3 is unchanged: the real host is a code constant, never a setting."""
    with pytest.raises(ValueError, match="validation error"):
        make_settings(
            INGEST_HTTP_BASE_URL=PREFIX, INGEST_HTTP_ALLOWED_HOSTS="raw.githubusercontent.com"
        )


BASE_ITEM = {"team1": "Alfa.example EC", "team2": "Beta.example FC"}


@pytest.mark.parametrize(
    ("item", "fields"),
    [
        ({"score": "2-1"}, {("score", "score_type")}),
        ({"score": [-1, 0]}, {("score", "score_pair")}),
        ({"score": [True, 0]}, {("score", "score_pair")}),
        ({"score": {"ft": [1, 0, 0]}}, {("score.ft", "score_pair")}),
        ({"score": {"ft": "1-0"}}, {("score.ft", "score_pair")}),
        ({"score": {"ft": [2, 1], "et": [1, 1]}}, {("score.et", "score_order")}),
        ({"team1": "A" * 201}, {("team1", "string_too_long")}),
        ({"team1": " "}, {("team1", "missing")}),
        ({"team2": None}, {("team2", "missing")}),
        ({"time": "16:00"}, {("date", "missing")}),
        ({"date": "29/03/2025"}, {("date", "date_parsing")}),
        ({"date": "2025-03-29", "time": "4pm"}, {("time", "time_parsing")}),
        ({"date": "2025-03-29", "time": "25:00"}, {("time", "time_parsing")}),
        ({"team2": "Alfa.example EC"}, {("match", "value_error")}),
        ({"score": {"ft": [1, 1], "p": [3, 3]}}, {("match", "value_error")}),
        ({"team1": "Alfa\u0001"}, {("external_id", "value_error"), ("home_ref", "value_error")}),
    ],
)
async def test_one_bad_item_is_one_rejected_row(
    make_settings: SettingsFactory, item: dict[str, object], fields: set[tuple[str, str]]
) -> None:
    body = json.dumps({"matches": [{**BASE_ITEM, **item}]}).encode()
    page, _ = await fetch(make_settings, httpx.Response(200, content=body, headers=PLAIN))
    assert page.items == []
    (row,) = page.rejected
    assert {(error.loc, error.type) for error in row.fields} == fields
    assert row.record_ref == "item:0"


async def test_the_capabilities(make_settings: SettingsFactory) -> None:
    async with provider(make_settings, Recorder()) as source:
        coverage = source.capabilities()
    assert (coverage.supports_updated_since, coverage.max_page_size) == (False, 500)


async def test_a_kickoff_in_a_dst_gap_is_refused(
    make_settings: SettingsFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A fictional competition in a DST zone: 01:30 on 2025-03-30 never happened in London,
    and 01:30 on 2025-10-26 happened twice (its first instant, BST, is kept)."""
    zoned = Competition("Liga .example", "Europe/London", ("2025",))
    monkeypatch.setitem(openfootball.OPENFOOTBALL, "xx.1", zoned)
    items = [
        {**BASE_ITEM, "date": "2025-03-30", "time": "01:30"},
        {"team1": "Beta.example FC", "team2": "Alfa.example EC", "date": "2025-10-26",
         "time": "01:30"},
    ]  # fmt: skip
    body = json.dumps({"matches": items}).encode()
    recorder = Recorder(httpx.Response(200, content=body, headers=PLAIN))
    async with provider(make_settings, recorder) as source:
        page = await source.fetch_matches("2025/xx.1", None, None)
    assert [(row.record_ref, row.fields) for row in page.rejected] == [
        ("item:0", (FieldError("time", "time_nonexistent"),))
    ]
    (item,) = page.items
    assert item.match.scheduled_at == datetime(2025, 10, 26, 0, 30, tzinfo=UTC)
