"""Catalog read API against PostgreSQL (fictional data only)."""

import uuid
from collections.abc import AsyncIterator
from datetime import date

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.main import create_app
from futverso.modules.catalog import service
from futverso.modules.catalog.models import Competition, CompetitionCategory, SeasonStatus
from tests.conftest import SettingsFactory, running_client
from tests.fixtures.catalog import COUNTRY, REGULATION_URI, valid_config

PROBLEM_JSON = "application/problem+json"
LIST_KEYS = {"items", "next_cursor", "meta"}
COMPETITION_KEYS = {"id", "slug", "name", "country_code", "level", "category"}
CLUB_KEYS = {"id", "slug", "canonical_name", "country_code", "state_code", "founded_date", "active"}


@pytest.fixture
async def client(
    migrated_database_url: str, make_settings: SettingsFactory
) -> AsyncIterator[AsyncClient]:
    app = create_app(make_settings(DATABASE_URL=migrated_database_url), configure_logs=False)
    async with running_client(app) as api:
        yield api


async def _competition(
    session: AsyncSession, slug: str = "liga-ficticia", country: str = COUNTRY
) -> Competition:
    return await service.create_competition(
        session, slug=slug, name="Liga Fictícia", country_code=country,
        category=CompetitionCategory.LEAGUE, level=1,
    )  # fmt: skip


async def _season(
    session: AsyncSession, competition: Competition, label: str, version: str = "2031-v1"
) -> uuid.UUID:
    ruleset = await service.register_ruleset(
        session, competition_id=competition.id, version=version, config=valid_config(),
        regulation_uri=REGULATION_URI, effective_from=date(2031, 1, 1),
    )  # fmt: skip
    season = await service.create_season(
        session, competition_id=competition.id, label=label, ruleset_id=ruleset.id,
        status=SeasonStatus.SCHEDULED, start_date=date(2031, 2, 1), end_date=date(2031, 12, 1),
    )  # fmt: skip
    return season.id


async def _db_order(session: AsyncSession, query: str) -> list[str]:
    return list((await session.scalars(text(query))).all())


async def _walk(
    client: AsyncClient, url: str, **query: str | int
) -> tuple[list[dict[str, object]], int]:
    """Follow ``next_cursor`` to the end; return every item and the number of pages."""
    items: list[dict[str, object]] = []
    pages = 0
    cursor: str | None = None
    while True:
        params = dict(query) if cursor is None else {**query, "cursor": cursor}
        response = await client.get(url, params=params)
        assert response.status_code == 200, response.text
        body = response.json()
        assert set(body) == LIST_KEYS
        items.extend(body["items"])
        pages += 1
        cursor = body["next_cursor"]
        if cursor is None:
            return items, pages
        assert pages < 100


async def test_empty_lists(client: AsyncClient) -> None:
    for url in ("/api/v1/competitions", "/api/v1/clubs"):
        response = await client.get(url)
        assert response.status_code == 200
        assert response.json() == {"items": [], "next_cursor": None, "meta": {"limit": 25}}


async def test_competitions_list_detail_and_filters(
    session: AsyncSession, client: AsyncClient
) -> None:
    await _competition(session, "liga-ficticia")
    await _competition(session, "copa-imaginaria", country="YY")
    response = await client.get("/api/v1/competitions")
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["copa-imaginaria", "liga-ficticia"]
    assert set(body["items"][0]) == COMPETITION_KEYS
    filtered = await client.get("/api/v1/competitions", params={"country_code": "YY"})
    assert [item["slug"] for item in filtered.json()["items"]] == ["copa-imaginaria"]
    league = await client.get("/api/v1/competitions", params={"category": "cup"})
    assert league.json()["items"] == []
    walked, pages = await _walk(client, "/api/v1/competitions", limit=1)
    assert [item["slug"] for item in walked] == ["copa-imaginaria", "liga-ficticia"]
    assert pages == 2
    detail = await client.get("/api/v1/competitions/liga-ficticia")
    assert detail.status_code == 200
    assert detail.json()["name"] == "Liga Fictícia"
    assert detail.json()["level"] == 1


async def test_club_traversal_is_complete_and_matches_the_database_order(
    session: AsyncSession, client: AsyncClient
) -> None:
    for index in range(30):
        await service.create_club(
            session, slug=f"clube-ficticio-{index:02d}", canonical_name="Clube Fictício",
            country_code=COUNTRY, state_code="AA" if index % 2 else "BB",
        )  # fmt: skip
    expected = await _db_order(session, "SELECT slug FROM club ORDER BY slug, id")
    items, pages = await _walk(client, "/api/v1/clubs", limit=7)
    assert [item["slug"] for item in items] == expected
    assert len({item["id"] for item in items}) == 30
    assert pages == 5
    filtered, _ = await _walk(client, "/api/v1/clubs", limit=4, state_code="AA")
    assert len(filtered) == 15
    assert {item["state_code"] for item in filtered} == {"AA"}


async def test_club_filters(session: AsyncSession, client: AsyncClient) -> None:
    await service.create_club(session, slug="clube-zz", canonical_name="Clube", country_code="ZZ")
    await service.create_club(
        session, slug="clube-yy", canonical_name="Clube", country_code="YY", active=False
    )
    by_country = await client.get("/api/v1/clubs", params={"country_code": "YY"})
    assert [item["slug"] for item in by_country.json()["items"]] == ["clube-yy"]
    inactive = await client.get("/api/v1/clubs", params={"active": "false"})
    assert [item["slug"] for item in inactive.json()["items"]] == ["clube-yy"]
    active = await client.get("/api/v1/clubs", params={"active": "true", "country_code": "ZZ"})
    assert [item["slug"] for item in active.json()["items"]] == ["clube-zz"]


async def test_cursor_cannot_be_replayed_with_other_filters(
    session: AsyncSession, client: AsyncClient
) -> None:
    for index in range(3):
        await service.create_club(
            session, slug=f"clube-{index}", canonical_name="Clube", country_code=COUNTRY
        )
    first = (await client.get("/api/v1/clubs", params={"limit": 1})).json()
    assert first["next_cursor"] is not None
    replay = await client.get(
        "/api/v1/clubs", params={"limit": 1, "active": "true", "cursor": first["next_cursor"]}
    )
    assert replay.status_code == 400
    assert replay.headers["content-type"] == PROBLEM_JSON
    assert replay.json()["code"] == "INVALID_CURSOR"
    # A different page size keeps the cursor valid (limit is not a filter).
    resized = await client.get("/api/v1/clubs", params={"limit": 2, "cursor": first["next_cursor"]})
    assert [item["slug"] for item in resized.json()["items"]] == ["clube-1", "clube-2"]


async def test_homonyms_are_separate_items(session: AsyncSession, client: AsyncClient) -> None:
    for slug in ("estrela-ficticia-aa", "estrela-ficticia-bb"):
        await service.create_club(
            session, slug=slug, canonical_name="Estrela Fictícia FC", country_code=COUNTRY
        )
    items = (await client.get("/api/v1/clubs")).json()["items"]
    assert [item["canonical_name"] for item in items] == ["Estrela Fictícia FC"] * 2
    assert len({item["id"] for item in items}) == 2


async def test_club_detail_with_ordered_aliases(session: AsyncSession, client: AsyncClient) -> None:
    club = await service.create_club(
        session, slug="clube-atletico-imaginario", canonical_name="Clube Atlético Imaginário",
        country_code=COUNTRY, founded_date=date(1931, 5, 4),
    )  # fmt: skip
    club_id = club.id
    await service.add_club_alias(
        session, club_id=club_id, name="Imaginario", valid_from=date(2000, 1, 1)
    )
    await service.add_club_alias(session, club_id=club_id, name="CA Imaginário")
    response = await client.get(f"/api/v1/clubs/{club_id}")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == CLUB_KEYS | {"aliases"}
    assert body["founded_date"] == "1931-05-04"
    assert body["aliases"] == [
        {"name": "CA Imaginário", "valid_from": None, "valid_to": None},
        {"name": "Imaginario", "valid_from": "2000-01-01", "valid_to": None},
    ]
    assert "normalized_name" not in response.text
    assert "created_at" not in response.text
    assert "updated_at" not in response.text


async def test_seasons_list_and_detail(session: AsyncSession, client: AsyncClient) -> None:
    competition = await _competition(session)
    competition_id = competition.id
    first = await _season(session, competition, "2031", version="2031-v1")
    await _season(session, competition, "2032", version="2032-v1")
    listing = await client.get("/api/v1/competitions/liga-ficticia/seasons")
    assert listing.status_code == 200
    items = listing.json()["items"]
    assert [item["label"] for item in items] == ["2032", "2031"]
    assert items[1]["ruleset"]["version"] == "2031-v1"
    assert items[1]["competition_id"] == str(competition_id)
    page, pages = await _walk(client, "/api/v1/competitions/liga-ficticia/seasons", limit=1)
    assert [item["label"] for item in page] == ["2032", "2031"]
    assert pages == 2
    filtered = await client.get(
        "/api/v1/competitions/liga-ficticia/seasons", params={"status": "completed"}
    )
    assert filtered.json()["items"] == []

    detail = await client.get(f"/api/v1/seasons/{first}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["competition"] == {
        "id": str(competition_id), "slug": "liga-ficticia", "name": "Liga Fictícia",
    }  # fmt: skip
    ruleset = body["ruleset"]
    assert ruleset["version"] == "2031-v1"
    assert ruleset["regulation_uri"] == REGULATION_URI
    assert ruleset["config"] == valid_config()
    stored = await _db_order(session, "SELECT checksum FROM ruleset WHERE version = '2031-v1'")
    assert ruleset["checksum"] == stored[0]
    assert "created_at" not in detail.text


async def test_season_cursor_is_bound_to_its_competition(
    session: AsyncSession, client: AsyncClient
) -> None:
    league = await _competition(session, "liga-ficticia")
    cup = await _competition(session, "copa-imaginaria")
    for label in ("2031", "2032"):
        await _season(session, league, label, version=f"{label}-v1")
        await _season(session, cup, label, version=f"{label}-v1")
    first = await client.get("/api/v1/competitions/liga-ficticia/seasons", params={"limit": 1})
    cursor = first.json()["next_cursor"]
    assert cursor is not None
    other = await client.get(
        "/api/v1/competitions/copa-imaginaria/seasons", params={"limit": 1, "cursor": cursor}
    )
    assert other.status_code == 400
    assert other.json()["code"] == "INVALID_CURSOR"


async def test_navigation_uses_only_identifiers_from_responses(
    session: AsyncSession, client: AsyncClient
) -> None:
    competition = await _competition(session)
    await _season(session, competition, "2031")
    await service.create_club(
        session, slug="estrela-ficticia", canonical_name="Estrela Fictícia FC", country_code=COUNTRY
    )
    slug = (await client.get("/api/v1/competitions")).json()["items"][0]["slug"]
    season_id = (await client.get(f"/api/v1/competitions/{slug}/seasons")).json()["items"][0]["id"]
    assert (await client.get(f"/api/v1/seasons/{season_id}")).status_code == 200
    club_id = (await client.get("/api/v1/clubs")).json()["items"][0]["id"]
    assert (await client.get(f"/api/v1/clubs/{club_id}")).status_code == 200


@pytest.mark.parametrize(
    "url",
    [
        "/api/v1/competitions/liga-inexistente",
        "/api/v1/competitions/liga-inexistente/seasons",
        f"/api/v1/seasons/{uuid.UUID(int=0)}",
        f"/api/v1/clubs/{uuid.UUID(int=0)}",
    ],
)
async def test_unknown_resources_are_404_problems(client: AsyncClient, url: str) -> None:
    response = await client.get(url)
    assert response.status_code == 404
    assert response.headers["content-type"] == PROBLEM_JSON
    body = response.json()
    assert body["code"] == "NOT_FOUND"
    assert "inexistente" not in body["detail"]
    assert str(uuid.UUID(int=0)) not in body["detail"]
