"""The licence gate of ``publish_release`` (02.4a, ADR-018). Fictional data."""

import uuid
from dataclasses import replace
from datetime import date

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.matches.errors import (
    InvalidStatusTransitionError,
    MatchValidationError,
    UnknownReferenceError,
)
from futverso.modules.matches.models import DatasetRelease, MatchRevision, MatchStatus, ReleaseCause
from futverso.modules.matches.rules import MatchState
from futverso.modules.matches.service import MatchUpdate, NewMatch
from futverso.modules.provenance import service
from futverso.modules.provenance.errors import SourceUsageNotPermittedError
from futverso.modules.provenance.models import LicenceStatus
from futverso.modules.provenance.service import SourceUses
from tests.integration.matches.builders import (
    OBSERVED,
    POSTPONED,
    create_match,
    finished,
    make_league,
    publish,
    scheduled,
)
from tests.integration.provenance.builders import observe, synthetic_source

INGESTION = ReleaseCause.INGESTION


def _new(
    stage_id: uuid.UUID, home: uuid.UUID, away: uuid.UUID, record: uuid.UUID | None
) -> NewMatch:
    return NewMatch(
        stage_id=stage_id, home_participation_id=home, away_participation_id=away,
        state=scheduled(), observed_at=OBSERVED, source_record_id=record,
    )  # fmt: skip


def _update(
    match_id: uuid.UUID, version: int, state: MatchState, record: uuid.UUID | None
) -> MatchUpdate:
    return MatchUpdate(
        match_id=match_id, expected_version=version, state=state, observed_at=OBSERVED,
        source_record_id=record,
    )  # fmt: skip


async def _count(session: AsyncSession, model: type[DatasetRelease | MatchRevision]) -> int:
    return int(await session.scalar(select(func.count()).select_from(model)) or 0)


async def _revision_sources(session: AsyncSession) -> list[uuid.UUID | None]:
    rows = await session.scalars(
        select(MatchRevision.source_record_id).order_by(MatchRevision.dataset_version)
    )
    return list(rows)


async def test_ingestion_links_every_revision_to_its_record(session: AsyncSession) -> None:
    league = await make_league(session)
    a, b = league.members[:2]
    source_id = (await synthetic_source(session)).id
    first = (await observe(session, source_id, "partida-1")).id
    second = (await observe(session, source_id, "partida-1", payload={"placar": [1, 0]})).id

    with pytest.raises(MatchValidationError):  # ingestion must name its record
        await publish(session, _new(league.stage_id, a, b, None), cause=INGESTION)
    created = await publish(session, _new(league.stage_id, a, b, first), cause=INGESTION)
    match_id = created.match_ids[0]
    await publish(session, _update(match_id, 1, finished(1, 0), second), cause=INGESTION)
    # The same state again from another record is a no-op: the record is not linked.
    third = (await observe(session, source_id, "partida-1", payload={"placar": "1x0"})).id
    noop = await publish(session, _update(match_id, 2, finished(1, 0), third), cause=INGESTION)

    assert noop.release is None
    assert await _revision_sources(session) == [first, second]
    await publish(
        session, _update(match_id, 2, finished(1, 1), None), cause=ReleaseCause.CORRECTION
    )
    assert await _revision_sources(session) == [first, second, None]  # manual corrections


async def test_unpublishable_sources_block_the_whole_release(session: AsyncSession) -> None:
    league = await make_league(session)
    a, b, c, d = league.members
    approved = (await synthetic_source(session)).id
    pending = (await synthetic_source(session, "fonte-pendente", uses=None)).id
    storage_only = (await synthetic_source(session, "so-armazena", SourceUses(storage=True))).id
    good = (await observe(session, approved, "partida-1")).id
    unapproved = (await observe(session, pending, "partida-2", payload=None, checksum="a" * 64)).id
    hidden = (await observe(session, storage_only, "partida-3")).id

    for record in (unapproved, hidden):
        with pytest.raises(SourceUsageNotPermittedError):
            await publish(
                session,
                _new(league.stage_id, a, b, good),
                _new(league.stage_id, c, d, record),
                cause=INGESTION,
            )
    with pytest.raises(UnknownReferenceError):
        await publish(session, _new(league.stage_id, a, b, uuid.uuid4()), cause=INGESTION)
    assert await _count(session, DatasetRelease) == 0
    assert await _count(session, MatchRevision) == 0


async def test_rejecting_a_source_keeps_what_was_published(session: AsyncSession) -> None:
    league = await make_league(session)
    a, b = league.members[:2]
    source_id = (await synthetic_source(session)).id
    record = (await observe(session, source_id)).id
    created = await publish(session, _new(league.stage_id, a, b, record), cause=INGESTION)

    await service.review_source_terms(
        session, source_id=source_id, status=LicenceStatus.REJECTED, reviewed_by="admin:licencas",
        reviewed_on=date(2031, 8, 10),
    )  # fmt: skip
    with pytest.raises(SourceUsageNotPermittedError):
        await publish(session, _update(created.match_ids[0], 1, POSTPONED, record), cause=INGESTION)
    assert await _revision_sources(session) == [record]  # published revisions stay


async def test_a_manual_release_may_cite_a_record(session: AsyncSession) -> None:
    league = await make_league(session)
    source_id = (await synthetic_source(session)).id
    record = (await observe(session, source_id)).id
    a, b = league.members[:2]
    match_id = await create_match(session, league.stage_id, a, b)
    await publish(session, _update(match_id, 1, POSTPONED, record))
    assert await _revision_sources(session) == [None, record]


async def test_an_award_over_a_played_match_is_a_correction(session: AsyncSession) -> None:
    league = await make_league(session)
    a, b = league.members[:2]
    match_id = await create_match(session, league.stage_id, a, b, finished(1, 1))
    walkover = replace(finished(3, 0), status=MatchStatus.AWARDED, note="Decisão fictícia")
    with pytest.raises(InvalidStatusTransitionError):
        await publish(session, _update(match_id, 1, walkover, None))
    result = await publish(
        session, _update(match_id, 1, walkover, None), cause=ReleaseCause.CORRECTION
    )
    assert result.revisions_written == 1


async def test_a_played_result_over_an_award_is_a_correction(session: AsyncSession) -> None:
    league = await make_league(session)
    source_id = (await synthetic_source(session)).id
    record = (await observe(session, source_id)).id
    a, b = league.members[:2]
    walkover = replace(finished(3, 0), status=MatchStatus.AWARDED, note="Decisão fictícia")
    match_id = await create_match(session, league.stage_id, a, b, walkover)
    played = finished(2, 2)
    with pytest.raises(InvalidStatusTransitionError):
        await publish(session, _update(match_id, 1, played, None))
    with pytest.raises(InvalidStatusTransitionError):
        await publish(session, _update(match_id, 1, played, record), cause=INGESTION)
    assert await _count(session, MatchRevision) == 1
    noted = replace(walkover, note="Decisão fictícia confirmada")  # award to award still works
    assert (await publish(session, _update(match_id, 1, noted, None))).revisions_written == 1
    result = await publish(
        session, _update(match_id, 2, played, None), cause=ReleaseCause.CORRECTION
    )
    assert result.revisions_written == 1
    assert await _count(session, MatchRevision) == 3
