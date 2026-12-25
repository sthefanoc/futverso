"""Source takedowns hide results from public reads (task 03.8a, ADR-030). Fictional data.

Two seasons. In the first, match 1 comes from source A and match 2 from A then B (its
current revision is B's); in the second, match 3 comes from A.
"""

import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.core.events import OutboxEvent
from futverso.main import create_app
from futverso.modules.catalog.models import Season
from futverso.modules.matches.models import DatasetRelease, MatchRevision, ReleaseCause
from futverso.modules.matches.service import MatchUpdate, NewMatch
from futverso.modules.provenance import public as provenance_public
from futverso.modules.provenance import service as provenance
from futverso.modules.provenance.errors import (
    ProvenanceValidationError,
    TakedownNotActiveError,
    TakedownSeasonUnknownError,
)
from futverso.modules.provenance.models import Source, SourceKind, TakedownAction
from futverso.modules.provenance.service import SourceUses
from tests.conftest import SettingsFactory, running_client
from tests.integration.matches.builders import OBSERVED, finished, make_league, publish
from tests.integration.matches.test_source_refs import ACQUIRED, NOW
from tests.integration.provenance.test_provenance_constraints import (
    GUARD,
    _fails,  # pyright: ignore[reportPrivateUsage]
)

ACTOR = "admin:teste"
WITHHOLD, REINSTATE = TakedownAction.WITHHOLD, TakedownAction.REINSTATE


@pytest.fixture
async def client(
    migrated_database_url: str, make_settings: SettingsFactory
) -> AsyncIterator[AsyncClient]:
    app = create_app(make_settings(DATABASE_URL=migrated_database_url), configure_logs=False)
    async with running_client(app) as api:
        yield api


@pytest.fixture
def connection(migrated_conninfo: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(migrated_conninfo, autocommit=True) as conn:
        yield conn


@dataclass(frozen=True, slots=True)
class World:
    alfa: uuid.UUID
    beta: uuid.UUID
    seasons: tuple[uuid.UUID, uuid.UUID]
    matches: tuple[uuid.UUID, uuid.UUID, uuid.UUID]


async def _source(session: AsyncSession, slug: str) -> Source:
    return await provenance.register_source(
        session, slug=slug, name=f"Fonte {slug}", kind=SourceKind.DATASET,
        homepage_url=f"https://{slug}.example/", attribution=f"Dados {slug}",
        is_synthetic=True, synthetic_uses=SourceUses(storage=True, display=True),
    )  # fmt: skip


async def _record(session: AsyncSession, source: Source, external_id: str) -> uuid.UUID:
    record = await provenance.record_observation(
        session, source_id=source.id, record_type="match", external_id=external_id,
        acquired_at=ACQUIRED, payload={"partida": external_id}, now=NOW,
    )  # fmt: skip
    return record.id


async def _world(session: AsyncSession) -> World:
    alfa, beta = await _source(session, "fonte-alfa"), await _source(session, "fonte-beta")
    first = await make_league(session, clubs=2)
    second = await make_league(session, clubs=2, label="2032")
    one, two = first.members
    created = await publish(
        session,
        NewMatch(stage_id=first.stage_id, home_participation_id=one, away_participation_id=two,
                 state=finished(2, 1), observed_at=OBSERVED,
                 source_record_id=await _record(session, alfa, "a-1")),
        NewMatch(stage_id=first.stage_id, home_participation_id=two, away_participation_id=one,
                 state=finished(0, 0), observed_at=OBSERVED,
                 source_record_id=await _record(session, alfa, "a-2")),
        NewMatch(stage_id=second.stage_id, home_participation_id=second.members[0],
                 away_participation_id=second.members[1], state=finished(3, 3),
                 observed_at=OBSERVED, source_record_id=await _record(session, alfa, "a-3")),
        cause=ReleaseCause.INGESTION,
    )  # fmt: skip
    m1, m2, m3 = created.match_ids
    await publish(
        session,
        MatchUpdate(match_id=m2, expected_version=1, state=finished(1, 0), observed_at=OBSERVED,
                    source_record_id=await _record(session, beta, "b-2")),
        cause=ReleaseCause.CORRECTION,
    )  # fmt: skip
    seasons = await session.scalars(select(Season.id).order_by(Season.label))
    first_season, second_season = seasons.all()
    return World(alfa.id, beta.id, (first_season, second_season), (m1, m2, m3))


async def _take(
    session: AsyncSession, world: World, action: TakedownAction, **kwargs: object
) -> None:
    await provenance.record_takedown(
        session, source_id=world.alfa, action=action, reason="Pedido fictício", actor=ACTOR,
        **kwargs,  # pyright: ignore[reportArgumentType]
    )  # fmt: skip


async def _states(client: AsyncClient, query: str = "") -> dict[str, str]:
    """``match id -> result_state`` of the listed matches, after checking each detail read
    agrees and a withdrawn one leaks nothing."""
    body = (await client.get(f"/api/v1/matches{query}")).json()
    states: dict[str, str] = {}
    for item in body["items"]:
        detail = (await client.get(f"/api/v1/matches/{item['id']}")).json()
        assert detail == item
        states[item["id"]] = item["result_state"]
        if item["result_state"] == "withdrawn":
            assert [item[k] for k in ("status", "score", "extra_time", "penalties", "counted")] == [
                None, None, None, None, False
            ]  # fmt: skip
            assert item["source_refs"] == []
            assert item["kickoff"]["local_date"] is not None  # the fixture stays
    return states


async def _counts(session: AsyncSession) -> tuple[int, int, int]:
    await session.rollback()
    return (
        await session.scalar(select(func.count()).select_from(MatchRevision)) or 0,
        await session.scalar(select(func.count()).select_from(DatasetRelease)) or 0,
        await session.scalar(
            select(func.count()).where(OutboxEvent.aggregate_type == "source")
        ) or 0,
    )  # fmt: skip


async def test_a_source_takedown_withdraws_its_results_only(
    session: AsyncSession, client: AsyncClient
) -> None:
    world = await _world(session)
    m1, m2, m3 = (str(m) for m in world.matches)
    assert await _states(client) == {m1: "available", m2: "available", m3: "available"}
    revisions, releases, events = await _counts(session)

    await _take(session, world, WITHHOLD)
    assert await _states(client) == {m1: "withdrawn", m2: "available", m3: "withdrawn"}
    assert await _states(client, "?status=finished") == {m2: "available"}
    refs = (await client.get(f"/api/v1/matches/{m2}")).json()["source_refs"]
    assert [ref["source"] for ref in refs] == ["fonte-beta"]  # A's older ref is hidden
    assert await _counts(session) == (revisions, releases, events + 1)  # nothing deleted

    await _take(session, world, REINSTATE)
    assert await _states(client, "?status=finished") == {
        m1: "available", m2: "available", m3: "available"
    }  # fmt: skip
    refs = (await client.get(f"/api/v1/matches/{m2}")).json()["source_refs"]
    assert [ref["source"] for ref in refs] == ["fonte-alfa", "fonte-beta"]
    with pytest.raises(TakedownNotActiveError):
        await _take(session, world, REINSTATE)


async def test_a_season_takedown_and_a_future_one(
    session: AsyncSession, client: AsyncClient
) -> None:
    world = await _world(session)
    m1, m2, m3 = (str(m) for m in world.matches)
    await _take(session, world, WITHHOLD, season_id=world.seasons[0])
    assert await _states(client) == {m1: "withdrawn", m2: "available", m3: "available"}
    with pytest.raises(TakedownNotActiveError):  # the source as a whole is not withheld
        await _take(session, world, REINSTATE)
    await _take(session, world, REINSTATE, season_id=world.seasons[0])

    later = datetime.now(UTC) + timedelta(days=1)
    await _take(session, world, WITHHOLD, effective_at=later)
    assert await _states(client) == {m1: "available", m2: "available", m3: "available"}
    record = (await session.scalar(
        select(MatchRevision.source_record_id).where(MatchRevision.match_id == world.matches[2])
    ))  # fmt: skip
    assert record is not None
    key = (record, world.seasons[1])
    assert await provenance_public.withheld_records(session, [key]) == set()
    assert await provenance_public.withheld_records(session, [key], now=later) == {key}


async def test_takedown_refusals_and_the_append_only_guard(
    session: AsyncSession, connection: psycopg.Connection
) -> None:
    world = await _world(session)
    with pytest.raises(TakedownSeasonUnknownError):
        await _take(session, world, WITHHOLD, season_id=world.alfa)
    with pytest.raises(ProvenanceValidationError):
        await _take(session, world, WITHHOLD, effective_at=datetime(2031, 1, 1))
    with pytest.raises(ProvenanceValidationError):
        await provenance.record_takedown(
            session, source_id=world.alfa, action=WITHHOLD, reason="linha\noutra", actor=ACTOR
        )
    await _take(session, world, WITHHOLD)
    with pytest.raises(ProvenanceValidationError):  # would sort before the withhold
        await _take(session, world, REINSTATE, effective_at=datetime(2020, 1, 1, tzinfo=UTC))
    for statement in (
        "UPDATE source_takedown SET reason = 'outro'",
        "UPDATE source_takedown SET action = 'reinstate'",
        "DELETE FROM source_takedown",
    ):
        _fails(connection, GUARD, statement)
