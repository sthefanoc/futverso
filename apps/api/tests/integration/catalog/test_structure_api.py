"""Stage and round read API against PostgreSQL (fictional data only)."""

import uuid
from collections.abc import AsyncIterator

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.main import create_app
from futverso.modules.catalog import service
from futverso.modules.catalog.models import StageType
from tests.conftest import SettingsFactory, running_client
from tests.fixtures.catalog import league_config, round_robin_rounds
from tests.integration.catalog.structure_builders import make_cup as _cup
from tests.integration.catalog.structure_builders import make_season as _season

PROBLEM_JSON = "application/problem+json"
LIST_KEYS = {"items", "next_cursor", "meta"}
STAGE_KEYS = {
    "id", "season_id", "slug", "name", "type", "sequence", "ruleset", "ruleset_source", "groups",
}  # fmt: skip
ROUND_KEYS = {"id", "stage_id", "sequence", "number", "label", "start_date", "end_date"}
HIDDEN = ("competition_id", "created_at", "updated_at", "participation_id", "group_code")


@pytest.fixture
async def client(
    migrated_database_url: str, make_settings: SettingsFactory
) -> AsyncIterator[AsyncClient]:
    app = create_app(make_settings(DATABASE_URL=migrated_database_url), configure_logs=False)
    async with running_client(app) as api:
        yield api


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


async def _league(session: AsyncSession, clubs: int, label: str = "2031") -> tuple[str, str]:
    """A league season with one stage and ``round_robin_rounds(clubs)`` rounds."""
    season = await _season(
        session, config=league_config(clubs, relegated=min(4, clubs // 4)), label=label
    )
    season_id = season.id
    stage = await service.create_stage(
        session, season_id=season_id, slug="pontos-corridos", name="Pontos corridos",
        type=StageType.LEAGUE, sequence=1,
    )  # fmt: skip
    stage_id = stage.id
    for sequence in range(1, round_robin_rounds(clubs) + 1):
        await service.create_round(
            session, stage_id=stage_id, sequence=sequence, number=sequence,
            label=f"Rodada {sequence}",
        )  # fmt: skip
    return str(season_id), str(stage_id)


async def test_round_walk_of_a_24_club_league(session: AsyncSession, client: AsyncClient) -> None:
    season_id, stage_id = await _league(session, 24)
    stages = (await client.get(f"/api/v1/seasons/{season_id}/stages")).json()["items"]
    assert [stage["id"] for stage in stages] == [stage_id]
    assert stages[0]["ruleset_source"] == "season"
    assert stages[0]["ruleset"]["version"] == "2031-v1"
    assert stages[0]["groups"] == []

    expected = list(
        (
            await session.scalars(
                text("SELECT id::text FROM round WHERE stage_id = :stage ORDER BY sequence, id"),
                {"stage": stage_id},
            )
        ).all()
    )
    items, pages = await _walk(client, f"/api/v1/stages/{stage_id}/rounds", limit=7)
    assert len(items) == 46
    assert pages == 7
    assert [item["id"] for item in items] == expected
    assert [item["sequence"] for item in items] == list(range(1, 47))
    assert set(items[0]) == ROUND_KEYS
    assert items[0]["label"] == "Rodada 1"
    default = (await client.get(f"/api/v1/stages/{stage_id}/rounds")).json()
    assert len(default["items"]) == 25
    assert default["meta"] == {"limit": 25}


async def test_cup_stages_show_effective_rulesets_and_groups(
    session: AsyncSession, client: AsyncClient
) -> None:
    season, stages = await _cup(session)
    season_id = season.id
    stage_ids = {slug: str(stage.id) for slug, stage in stages.items()}
    response = await client.get(f"/api/v1/seasons/{season_id}/stages")
    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["slug"] for item in items] == ["fase-de-grupos", "quartas-de-final", "final"]
    assert [item["sequence"] for item in items] == [1, 2, 3]
    assert set(items[0]) == STAGE_KEYS
    assert items[0]["groups"] == ["A", "B", "C", "D"]
    assert items[1]["groups"] == items[2]["groups"] == []
    assert {item["ruleset_source"] for item in items} == {"stage"}
    assert [item["ruleset"]["version"] for item in items] == [
        "grupos-v1",
        "mata-mata-v1",
        "final-v1",
    ]
    for hidden in HIDDEN:
        assert hidden not in response.text, hidden

    knockout, _ = await _walk(client, f"/api/v1/seasons/{season_id}/stages", type="knockout")
    assert [item["slug"] for item in knockout] == ["quartas-de-final", "final"]
    walked, pages = await _walk(client, f"/api/v1/seasons/{season_id}/stages", limit=2)
    assert [item["slug"] for item in walked] == ["fase-de-grupos", "quartas-de-final", "final"]
    assert pages == 2

    rounds = await client.get(f"/api/v1/stages/{stage_ids['quartas-de-final']}/rounds")
    assert rounds.json()["items"][0] | {"id": None} == {
        "id": None, "stage_id": stage_ids["quartas-de-final"], "sequence": 1, "number": None,
        "label": "Ida e volta - Quartas", "start_date": "2031-08-01", "end_date": "2031-08-08",
    }  # fmt: skip
    empty = await client.get(f"/api/v1/stages/{stage_ids['fase-de-grupos']}/rounds")
    assert empty.json() == {"items": [], "next_cursor": None, "meta": {"limit": 25}}


async def test_season_without_stages_is_an_empty_list(
    session: AsyncSession, client: AsyncClient
) -> None:
    season = await _season(session)
    response = await client.get(f"/api/v1/seasons/{season.id}/stages")
    assert response.json() == {"items": [], "next_cursor": None, "meta": {"limit": 25}}


@pytest.mark.parametrize(
    "url",
    [
        f"/api/v1/seasons/{uuid.UUID(int=0)}/stages",
        f"/api/v1/stages/{uuid.UUID(int=0)}/rounds",
    ],
)
async def test_unknown_parents_are_404_problems(client: AsyncClient, url: str) -> None:
    response = await client.get(url)
    assert response.status_code == 404
    assert response.headers["content-type"] == PROBLEM_JSON
    body = response.json()
    assert body["code"] == "NOT_FOUND"
    assert str(uuid.UUID(int=0)) not in body["detail"]


async def test_cursors_are_bound_to_their_parent_and_filters(
    session: AsyncSession, client: AsyncClient
) -> None:
    first_season, first_stage = await _league(session, 4, label="2031")
    second_season, second_stage = await _league(session, 4, label="2032")
    for sequence in (2, 3):
        await service.create_stage(
            session, season_id=uuid.UUID(first_season), slug=f"extra-{sequence}",
            name="Extra", type=StageType.LEAGUE, sequence=sequence,
        )  # fmt: skip

    rounds = (await client.get(f"/api/v1/stages/{first_stage}/rounds", params={"limit": 2})).json()
    replayed = await client.get(
        f"/api/v1/stages/{second_stage}/rounds", params={"cursor": rounds["next_cursor"]}
    )
    assert replayed.status_code == 400
    assert replayed.json()["code"] == "INVALID_CURSOR"

    stages_url = f"/api/v1/seasons/{first_season}/stages"
    stages = (await client.get(stages_url, params={"limit": 1})).json()
    assert stages["next_cursor"] is not None
    other_season = await client.get(
        f"/api/v1/seasons/{second_season}/stages", params={"cursor": stages["next_cursor"]}
    )
    assert other_season.status_code == 400
    filtered = await client.get(
        stages_url, params={"type": "league", "cursor": stages["next_cursor"]}
    )
    assert filtered.status_code == 400
    assert filtered.headers["content-type"] == PROBLEM_JSON


async def test_navigation_from_competition_to_rounds(
    session: AsyncSession, client: AsyncClient
) -> None:
    await _league(session, 4)
    slug = (await client.get("/api/v1/competitions")).json()["items"][0]["slug"]
    season_id = (await client.get(f"/api/v1/competitions/{slug}/seasons")).json()["items"][0]["id"]
    assert (await client.get(f"/api/v1/seasons/{season_id}")).status_code == 200
    stage = (await client.get(f"/api/v1/seasons/{season_id}/stages")).json()["items"][0]
    assert stage["season_id"] == season_id
    rounds = (await client.get(f"/api/v1/stages/{stage['id']}/rounds")).json()["items"]
    assert len(rounds) == round_robin_rounds(4)
    assert {item["stage_id"] for item in rounds} == {stage["id"]}
