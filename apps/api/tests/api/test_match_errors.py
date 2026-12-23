"""Match request errors that are rejected before any database access."""

import json

import pytest

from futverso.core.pagination import encode_cursor
from futverso.main import create_app
from futverso.modules.matches.queries import MATCHES_SCOPE, MatchQuery
from tests.conftest import SettingsFactory, running_client

PROBLEM_JSON = "application/problem+json"
ID = "00000000-0000-4000-8000-000000000000"
NO_FILTERS = MatchQuery().fingerprint()


@pytest.mark.parametrize(
    "url",
    [
        "/api/v1/matches?limit=0",
        "/api/v1/matches?limit=101",
        "/api/v1/matches?status=played",
        "/api/v1/matches?season_id=not-a-uuid",
        "/api/v1/matches?club_id=12345",
        "/api/v1/matches?from=2031-02-30",
        "/api/v1/matches?to=08/08/2031",
        "/api/v1/matches?from=2031-08-09&to=2031-08-08",
        "/api/v1/matches?from_=2031-08-08",
        "/api/v1/matches?sort=kickoff",
        "/api/v1/matches?home_club_id=" + ID,
        "/api/v1/matches/not-a-uuid",
    ],
)
async def test_invalid_requests_are_422_problems(make_settings: SettingsFactory, url: str) -> None:
    async with running_client(create_app(make_settings(), configure_logs=False)) as client:
        response = await client.get(url)
    assert response.status_code == 422, response.text
    assert response.headers["content-type"] == PROBLEM_JSON
    assert response.json()["code"] == "VALIDATION_ERROR"


async def test_inverted_date_range_names_no_input(make_settings: SettingsFactory) -> None:
    async with running_client(create_app(make_settings(), configure_logs=False)) as client:
        response = await client.get("/api/v1/matches?from=2031-08-09&to=2031-08-08")
    assert "2031-08-0" not in json.dumps(response.json())


def _cursor(keys: list[str], filters: dict[str, str | None] = NO_FILTERS) -> str:
    return encode_cursor(MATCHES_SCOPE, filters, keys)


GOOD_DATE, GOOD_AT = "2031-08-08", "2031-08-08T23:30:00.000000Z"


@pytest.mark.parametrize(
    "cursor",
    [
        _cursor([GOOD_DATE, GOOD_AT]),  # two keys
        _cursor([GOOD_DATE, GOOD_AT, ID, ID]),  # four keys
        _cursor(["2031-8-8", GOOD_AT, ID]),
        _cursor([" 2031-08-08", GOOD_AT, ID]),
        _cursor([GOOD_DATE, "2031-08-08T23:30:00Z", ID]),
        _cursor([GOOD_DATE, "2031-08-08T23:30:00.000000+00:00", ID]),
        _cursor([GOOD_DATE, GOOD_AT, ID.upper().replace("-", "")]),
        _cursor([GOOD_DATE, GOOD_AT, "not-a-uuid"]),
        encode_cursor("stages:sequence-asc", NO_FILTERS, [GOOD_DATE, GOOD_AT, ID]),
        _cursor([GOOD_DATE, GOOD_AT, ID], {**NO_FILTERS, "status": "finished"}),
    ],
)
async def test_invalid_cursors_are_400_problems(
    make_settings: SettingsFactory, cursor: str
) -> None:
    async with running_client(create_app(make_settings(), configure_logs=False)) as client:
        response = await client.get("/api/v1/matches", params={"cursor": cursor})
    assert response.status_code == 400
    assert response.headers["content-type"] == PROBLEM_JSON
    assert response.json()["code"] == "INVALID_CURSOR"
