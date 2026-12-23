"""Catalog request errors that are rejected before any database access."""

import json

import pytest

from futverso.core.pagination import encode_cursor
from futverso.main import create_app
from tests.conftest import SettingsFactory, running_client

PROBLEM_JSON = "application/problem+json"
CLUB_ID = "00000000-0000-4000-8000-000000000000"


@pytest.mark.parametrize(
    ("url", "submitted"),
    [
        ("/api/v1/competitions?limit=0", "0"),
        ("/api/v1/competitions?limit=101", "101"),
        ("/api/v1/competitions?limit=ten", "ten"),
        ("/api/v1/competitions?country_code=zz", "zz"),
        ("/api/v1/competitions?category=friendly", "friendly"),
        ("/api/v1/competitions?sort=label", "label"),
        ("/api/v1/competitions?name=Liga", "Liga"),
        ("/api/v1/clubs?state_code=TOOLONG", "TOOLONG"),
        ("/api/v1/clubs?active=maybe", "maybe"),
        ("/api/v1/clubs?order_by=canonical_name", "canonical_name"),
        ("/api/v1/competitions/Not_A_Slug", "Not_A_Slug"),
        ("/api/v1/competitions/" + "a" * 81, "a" * 81),
        ("/api/v1/competitions/Liga/seasons", "Liga"),
        ("/api/v1/competitions/liga-ficticia/seasons?status=postponed", "postponed"),
        ("/api/v1/competitions/liga-ficticia/seasons?limit=500", "500"),
        ("/api/v1/seasons/not-a-uuid", "not-a-uuid"),
        ("/api/v1/clubs/12345", "12345"),
        (f"/api/v1/seasons/{CLUB_ID}/stages?type=final", "final"),
        (f"/api/v1/seasons/{CLUB_ID}/stages?limit=101", "101"),
        (f"/api/v1/seasons/{CLUB_ID}/stages?sort=sequence", "sequence"),
        (f"/api/v1/stages/{CLUB_ID}/rounds?limit=0", "0"),
        (f"/api/v1/stages/{CLUB_ID}/rounds?number=1", "1"),
    ],
)
async def test_invalid_requests_are_422_problems(
    make_settings: SettingsFactory, url: str, submitted: str
) -> None:
    async with running_client(create_app(make_settings(), configure_logs=False)) as client:
        response = await client.get(url)
    assert response.status_code == 422
    assert response.headers["content-type"] == PROBLEM_JSON
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert body["instance"] == url.split("?")[0]
    submitted = (
        url.rsplit("=", 1)[-1]
        if "?" in url
        else url.rsplit("/", 2)[-2 if url.endswith("seasons") else -1]
    )
    assert submitted not in json.dumps(body["errors"])


async def test_unknown_query_parameter_is_named_in_the_error(
    make_settings: SettingsFactory,
) -> None:
    async with running_client(create_app(make_settings(), configure_logs=False)) as client:
        response = await client.get("/api/v1/clubs?colour=ZZ")
    assert response.status_code == 422
    assert response.json()["errors"] == [
        {
            "loc": ["query", "colour"],
            "msg": "Extra inputs are not permitted",
            "type": "extra_forbidden",
        }
    ]


@pytest.mark.parametrize(
    "url",
    [
        "/api/v1/competitions?cursor=!!!!",
        "/api/v1/competitions?cursor=" + "A" * 600,
        "/api/v1/clubs?cursor=" + encode_cursor("competitions:slug-asc", {}, ["a", CLUB_ID]),
        # Issued for the clubs list without filters, replayed with a filter.
        "/api/v1/clubs?country_code=ZZ&cursor="
        + encode_cursor(
            "clubs:slug-asc",
            {"country_code": None, "state_code": None, "active": None},
            ["a", CLUB_ID],
        ),
        # Right scope and filters, but the id key is not a UUID.
        "/api/v1/clubs?cursor="
        + encode_cursor(
            "clubs:slug-asc",
            {"country_code": None, "state_code": None, "active": None},
            ["a", "not-a-uuid"],
        ),
    ],
)
async def test_invalid_cursors_are_400_problems(make_settings: SettingsFactory, url: str) -> None:
    async with running_client(create_app(make_settings(), configure_logs=False)) as client:
        response = await client.get(url)
    assert response.status_code == 400
    assert response.headers["content-type"] == PROBLEM_JSON
    body = response.json()
    assert body["code"] == "INVALID_CURSOR"
    assert body["detail"] == "The cursor is invalid for this request."
    assert "cursor=" not in body["instance"]


ROUNDS_URL = f"/api/v1/stages/{CLUB_ID}/rounds"
STAGES_URL = f"/api/v1/seasons/{CLUB_ID}/stages"


def _rounds_cursor(sequence: str, stage_id: str = CLUB_ID) -> str:
    return encode_cursor("rounds:sequence-asc", {"stage": stage_id}, [sequence, CLUB_ID])


@pytest.mark.parametrize(
    "url",
    [
        # Malformed sequence keys: parsed strictly, never with a lenient int().
        *(
            f"{ROUNDS_URL}?cursor={_rounds_cursor(key)}"
            for key in ("abc", "0", " 5", "+5", "-1", "05", "1.0", "\u0665", "32768", "99999")
        ),
        # Issued for another stage of the same scope.
        f"{ROUNDS_URL}?cursor=" + _rounds_cursor("3", "00000000-0000-4000-8000-000000000001"),
        # A rounds cursor replayed on the stages list.
        f"{STAGES_URL}?cursor=" + _rounds_cursor("3"),
        # Issued for the unfiltered stages list, replayed with a type filter.
        f"{STAGES_URL}?type=group&cursor="
        + encode_cursor("stages:sequence-asc", {"season": CLUB_ID, "type": None}, ["2", CLUB_ID]),
    ],
)
async def test_invalid_structure_cursors_are_rejected_before_the_database(
    make_settings: SettingsFactory, url: str
) -> None:
    # The default test settings point at no database: a 400 proves no query ran.
    async with running_client(create_app(make_settings(), configure_logs=False)) as client:
        response = await client.get(url)
    assert response.status_code == 400
    assert response.headers["content-type"] == PROBLEM_JSON
    assert response.json()["code"] == "INVALID_CURSOR"
