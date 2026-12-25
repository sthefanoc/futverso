"""Match read API against PostgreSQL (fictional data only)."""

import base64
import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from futverso.core.db import create_sessionmaker
from futverso.main import create_app
from futverso.modules.matches import queries
from futverso.modules.matches.models import MatchStatus, TimePrecision
from futverso.modules.matches.rules import MatchState, Score
from futverso.modules.matches.service import NewMatch
from tests.conftest import SettingsFactory, running_client
from tests.integration.matches.builders import (
    OBSERVED,
    POSTPONED,
    create_match,
    finished,
    make_cup_fixtures,
    make_league,
    publish,
    scheduled,
    update,
)

PROBLEM_JSON = "application/problem+json"
LIST_KEYS = {"items", "next_cursor", "meta"}
MATCH_KEYS = {
    "id", "season_id", "stage_id", "round_id", "leg", "home", "away", "status", "kickoff",
    "venue_id", "neutral_venue", "score", "extra_time", "penalties", "counted", "revision",
    "source_refs", "result_state",
}  # fmt: skip
DAY = date(2031, 8, 8)


@pytest.fixture
async def client(
    migrated_database_url: str, make_settings: SettingsFactory
) -> AsyncIterator[AsyncClient]:
    app = create_app(make_settings(DATABASE_URL=migrated_database_url), configure_logs=False)
    async with running_client(app) as api:
        yield api


async def _walk(client: AsyncClient, **query: str | int) -> tuple[list[dict[str, Any]], int]:
    """Follow ``next_cursor`` to the end; return every item and the number of pages."""
    items: list[dict[str, Any]] = []
    pages = 0
    cursor: str | None = None
    while True:
        params = dict(query) if cursor is None else {**query, "cursor": cursor}
        response = await client.get("/api/v1/matches", params=params)
        assert response.status_code == 200, response.text
        body = response.json()
        assert set(body) == LIST_KEYS
        items.extend(body["items"])
        pages += 1
        cursor = body["next_cursor"]
        if cursor is None:
            return items, pages
        assert pages < 100


def _ids(body: dict[str, Any]) -> list[str]:
    return [str(item["id"]) for item in body["items"]]


def _state(index: int) -> MatchState:
    """Mixed kickoffs: exact times over three days, date-only days, and unknown dates."""
    if index % 5 == 3:
        return MatchState(
            status=MatchStatus.SCHEDULED,
            time_precision=TimePrecision.DATE_ONLY,
            local_date=DAY + timedelta(days=index % 3),
        )
    if index % 5 == 4:
        return POSTPONED  # unknown date
    kickoff = datetime(2031, 8, 8, 19, 0, tzinfo=UTC) + timedelta(days=index % 3, hours=index % 4)
    return MatchState(
        status=MatchStatus.SCHEDULED,
        time_precision=TimePrecision.EXACT,
        scheduled_at=kickoff,
        local_date=kickoff.date(),
    )


async def _thirty_matches(session: AsyncSession) -> list[uuid.UUID]:
    league = await make_league(session, clubs=6)
    pairs = [(home, away) for home in league.members for away in league.members if home != away]
    assert len(pairs) == 30
    result = await publish(
        session,
        *(
            NewMatch(
                stage_id=league.stage_id, home_participation_id=home,
                away_participation_id=away, state=_state(index), observed_at=OBSERVED,
            )
            for index, (home, away) in enumerate(pairs)
        ),
    )  # fmt: skip
    return result.match_ids


async def test_walk_over_mixed_precisions_returns_each_match_once_in_db_order(
    session: AsyncSession, client: AsyncClient
) -> None:
    created = await _thirty_matches(session)
    items, pages = await _walk(client, limit=7)
    assert pages == 5
    ids = [str(item["id"]) for item in items]
    assert sorted(ids) == sorted(str(match_id) for match_id in created)
    assert len(set(ids)) == 30
    db_order = await session.scalars(text("SELECT id FROM match ORDER BY sort_on, sort_at, id"))
    assert ids == [str(row) for row in db_order]
    precisions = [item["kickoff"]["precision"] for item in items]
    assert precisions[-6:] == ["unknown"] * 6  # unknown dates last
    first_day = [
        item["kickoff"]["precision"]
        for item in items
        if item["kickoff"]["local_date"] == DAY.isoformat()
    ]
    assert "date_only" in first_day
    assert first_day == sorted(first_day, key=lambda kind: kind != "exact")  # date-only last


async def test_filters_alone_and_combined(session: AsyncSession, client: AsyncClient) -> None:
    league = await make_league(session, clubs=4)
    a, b, c, _ = league.members
    first = await create_match(session, league.stage_id, a, b)
    second = await create_match(session, league.stage_id, b, c)
    await publish(session, update(first, 1, finished(2, 1)))
    club_b = await session.scalar(
        text("SELECT club_id FROM participation WHERE id = :id"), {"id": b}
    )
    club_a = await session.scalar(
        text("SELECT club_id FROM participation WHERE id = :id"), {"id": a}
    )
    season = await session.scalar(
        text("SELECT season_id FROM stage WHERE id = :id"), {"id": league.stage_id}
    )

    async def ids(**params: str) -> list[str]:
        response = await client.get("/api/v1/matches", params=params)
        assert response.status_code == 200, response.text
        return _ids(response.json())

    both = sorted([str(first), str(second)])
    assert sorted(await ids(season_id=str(season))) == both
    assert sorted(await ids(stage_id=str(league.stage_id))) == both
    assert sorted(await ids(club_id=str(club_b))) == both  # home in one, away in the other
    assert await ids(club_id=str(club_a)) == [str(first)]
    assert await ids(status="finished") == [str(first)]
    assert await ids(status="scheduled", club_id=str(club_b)) == [str(second)]
    assert sorted(await ids(**{"from": "2031-08-08", "to": "2031-08-08"})) == both
    assert await ids(**{"from": "2031-08-09"}) == []
    assert await ids(to="2031-08-07") == []
    undated = await create_match(session, league.stage_id, c, a, POSTPONED)
    assert str(undated) in await ids()
    assert sorted(await ids(**{"from": "2031-08-08", "to": "9999-12-31"})) == both
    unknown = str(uuid.uuid4())
    for name in ("season_id", "stage_id", "round_id", "club_id"):
        assert await ids(**{name: unknown}) == []


async def test_round_filter_and_knockout_scores_are_serialized_separately(
    session: AsyncSession, client: AsyncClient
) -> None:
    cup = await make_cup_fixtures(session)
    home, away = cup.members["final"]
    final_round = cup.rounds["final"]
    match_id = await create_match(
        session, cup.stages["final"].id, home, away,
        finished(1, 1, extra=Score(0, 0), penalties=Score(5, 4)), round_id=final_round,
        slot="final",
    )  # fmt: skip
    body = (await client.get("/api/v1/matches", params={"round_id": str(final_round)})).json()
    assert _ids(body) == [str(match_id)]
    match = body["items"][0]
    assert set(match) == MATCH_KEYS
    assert match["score"] == {"home": 1, "away": 1}
    assert match["extra_time"] == {"home": 0, "away": 0}
    assert match["penalties"] == {"home": 5, "away": 4}
    assert match["status"] == "finished"
    assert match["counted"] is True
    assert match["kickoff"] == {
        "precision": "exact", "local_date": "2031-08-08", "at": "2031-08-08T23:30:00Z",
    }  # fmt: skip
    assert match["revision"]["observed_at"].endswith("Z")
    assert match["revision"]["published_at"].endswith("Z")
    clubs = dict((await session.execute(text("SELECT id, club_id FROM participation"))).all())
    assert match["home"] == {"participation_id": str(home), "club_id": str(clubs[home])}
    assert match["away"] == {"participation_id": str(away), "club_id": str(clubs[away])}


async def test_meta_dataset_version(session: AsyncSession, client: AsyncClient) -> None:
    empty = (await client.get("/api/v1/matches")).json()
    assert empty == {
        "items": [],
        "next_cursor": None,
        "meta": {"limit": 25, "dataset_version": None},
    }
    league = await make_league(session, clubs=2)
    match_id = await create_match(session, league.stage_id, league.members[0], league.members[1])
    await publish(session, update(match_id, 1, POSTPONED))
    body = (await client.get("/api/v1/matches")).json()
    assert body["meta"] == {"limit": 25, "dataset_version": 2}
    assert body["items"][0]["revision"]["version"] == 2
    assert body["items"][0]["revision"]["dataset_version"] == 2
    assert body["items"][0]["kickoff"] == {"precision": "unknown", "local_date": None, "at": None}
    assert body["items"][0]["score"] is None


async def test_match_detail(session: AsyncSession, client: AsyncClient) -> None:
    league = await make_league(session, clubs=2)
    match_id = await create_match(
        session, league.stage_id, league.members[0], league.members[1], scheduled()
    )
    response = await client.get(f"/api/v1/matches/{match_id}")
    assert response.status_code == 200
    assert response.json()["id"] == str(match_id)
    assert set(response.json()) == MATCH_KEYS
    missing = await client.get(f"/api/v1/matches/{uuid.uuid4()}")
    assert missing.status_code == 404
    assert missing.headers["content-type"].startswith(PROBLEM_JSON)
    assert missing.json()["detail"] == "Match not found."


async def test_cursor_replayed_with_other_filters_or_tampered_is_400(
    session: AsyncSession, client: AsyncClient
) -> None:
    await _thirty_matches(session)
    cursor = (await client.get("/api/v1/matches", params={"limit": 7})).json()["next_cursor"]
    assert cursor
    replayed = await client.get(
        "/api/v1/matches", params={"limit": 7, "cursor": cursor, "status": "scheduled"}
    )
    assert replayed.status_code == 400
    assert replayed.json()["code"] == "INVALID_CURSOR"
    payload = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
    for keys in (payload["k"][:2], [payload["k"][0], "2031-08-08T23:30:00Z", payload["k"][2]]):
        forged = base64.urlsafe_b64encode(json.dumps({**payload, "k": keys}).encode()).decode()
        response = await client.get(
            "/api/v1/matches", params={"limit": 7, "cursor": forged.rstrip("=")}
        )
        assert response.status_code == 400, keys
        assert response.json()["code"] == "INVALID_CURSOR"


async def test_list_reads_one_repeatable_read_snapshot_and_the_pool_resets_it(
    migrated_database_url: str,
) -> None:
    engine = create_async_engine(migrated_database_url, pool_size=1, max_overflow=0)
    try:
        factory = create_sessionmaker(engine)
        async with factory() as first:
            await queries.list_matches(first, queries.MatchQuery(), limit=1, cursor=None)
            level = await first.scalar(text("SHOW transaction_isolation"))
            assert level == "repeatable read"
        async with factory() as second:  # same pooled connection
            assert await second.scalar(text("SHOW transaction_isolation")) == "read committed"
    finally:
        await engine.dispose()
