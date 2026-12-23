"""Point adjustments: publication, lineage, errors and database guards (ADR-019)."""

import asyncio
import uuid
from datetime import date
from typing import LiteralString

import psycopg
import pytest
from psycopg import errors
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from futverso.core.events import OutboxEvent
from futverso.modules.matches import public, repository
from futverso.modules.matches.errors import (
    InvalidAdjustmentError,
    MatchValidationError,
    MatchVersionConflictError,
    NotStageMemberError,
    SlotConflictError,
    UnknownReferenceError,
)
from futverso.modules.matches.models import AdjustmentAction, PointAdjustment, ReleaseCause
from futverso.modules.matches.service import AdjustmentAmendment, AdjustmentRevocation
from futverso.modules.provenance.errors import SourceUsageNotPermittedError
from tests.integration.locks import backend_pid, wait_until_waiting_on_lock
from tests.integration.matches.builders import League, adjust, deduction, make_league, publish
from tests.integration.provenance.builders import observe, synthetic_source


def amend(target: uuid.UUID, points: int, **kwargs: object) -> AdjustmentAmendment:
    return AdjustmentAmendment(
        supersedes_id=target,
        points=points,
        reason="Fictional appeal ruling",
        effective_on=date(2031, 9, 15),
        **kwargs,  # pyright: ignore[reportArgumentType]
    )


def revoke(target: uuid.UUID) -> AdjustmentRevocation:
    return AdjustmentRevocation(
        supersedes_id=target, reason="Fictional decision overturned", effective_on=date(2031, 10, 1)
    )


async def _in_effect(session: AsyncSession, league: League, version: int) -> list[int]:
    facts = await public.stage_adjustments_as_of(session, league.stage_id, version)
    return [fact.points for fact in facts]


async def test_a_deduction_is_published_with_its_lineage(session: AsyncSession) -> None:
    league = await make_league(session)
    first = league.members[0]
    [root] = await adjust(session, deduction(league.stage_id, first, -3))
    [amended] = await adjust(session, amend(root, -6))
    [revoked] = await adjust(session, revoke(amended))

    rows = {row.id: row for row in await session.scalars(select(PointAdjustment))}
    assert (rows[root].action, rows[root].points, rows[root].dataset_version) == ("apply", -3, 1)
    assert (rows[amended].supersedes_id, rows[amended].points) == (root, -6)
    assert rows[amended].participation_id == first
    assert (rows[revoked].action, rows[revoked].points) == (AdjustmentAction.REVOKE, None)
    assert [await _in_effect(session, league, v) for v in (1, 2, 3)] == [[-3], [-6], []]
    facts = await public.stage_adjustments_as_of(session, league.stage_id, 2)
    assert facts[0].effective_on == date(2031, 9, 15)
    assert facts[0].reason == "Fictional appeal ruling"


async def test_as_of_orders_by_effective_date_and_ignores_other_stages(
    session: AsyncSession,
) -> None:
    league = await make_league(session)
    a, b = league.members[:2]
    await adjust(
        session,
        deduction(league.stage_id, a, -1, effective_on=date(2031, 12, 1)),
        deduction(league.stage_id, b, 2, effective_on=date(2031, 11, 1)),
    )
    assert await _in_effect(session, league, 1) == [2, -1]
    assert await public.stage_adjustments_as_of(session, uuid.uuid4(), 1) == []


async def test_a_slot_makes_the_import_idempotent(session: AsyncSession) -> None:
    league = await make_league(session)
    first = league.members[0]
    decision = deduction(league.stage_id, first, slot="decisao-1")
    await adjust(session, decision)

    again = await publish(session, adjustments=(decision,))
    assert again.release is None
    with pytest.raises(SlotConflictError):
        await publish(
            session, adjustments=(deduction(league.stage_id, first, -4, slot="decisao-1"),)
        )
    assert await session.scalar(select(func.count()).select_from(PointAdjustment)) == 1
    assert await session.scalar(select(func.count()).select_from(OutboxEvent)) == 1


async def test_a_row_is_superseded_only_once(session: AsyncSession) -> None:
    league = await make_league(session)
    [root] = await adjust(session, deduction(league.stage_id, league.members[0]))
    await adjust(session, amend(root, -5))
    with pytest.raises(MatchVersionConflictError):
        await publish(session, adjustments=(revoke(root),))
    with pytest.raises(MatchVersionConflictError):
        await publish(session, adjustments=(amend(root, -1), revoke(root)))


async def test_a_revocation_cannot_be_superseded(session: AsyncSession) -> None:
    league = await make_league(session)
    [root] = await adjust(session, deduction(league.stage_id, league.members[0]))
    [revoked] = await adjust(session, revoke(root))
    with pytest.raises(InvalidAdjustmentError):
        await publish(session, adjustments=(amend(revoked, -1),))


@pytest.mark.parametrize(
    ("points", "reason", "extra", "error"),
    [
        (0, "Fictional", {}, InvalidAdjustmentError),
        (100, "Fictional", {}, InvalidAdjustmentError),
        (-100, "Fictional", {}, InvalidAdjustmentError),
        (-3, "  ", {}, InvalidAdjustmentError),
        (-3, "Fictional", {"effective_on": date(1849, 12, 31)}, InvalidAdjustmentError),
        (-3, "Fictional", {"decision_uri": "http://tribunal.example/1"}, InvalidAdjustmentError),
        (-3, "Fictional", {"slot": "Not A Slug"}, InvalidAdjustmentError),
        (-3, "Fictional", {"effective_round_id": uuid.uuid4()}, UnknownReferenceError),
    ],
)
async def test_invalid_adjustments_write_nothing(
    session: AsyncSession,
    points: int,
    reason: str,
    extra: dict[str, object],
    error: type[Exception],
) -> None:
    league = await make_league(session)
    with pytest.raises(error):
        await publish(
            session,
            adjustments=(
                deduction(league.stage_id, league.members[0], points, reason=reason, **extra),
            ),
        )
    assert await session.scalar(select(func.count()).select_from(PointAdjustment)) == 0
    assert await session.scalar(select(func.count()).select_from(OutboxEvent)) == 0


async def test_the_bounds_are_accepted(session: AsyncSession) -> None:
    league = await make_league(session)
    a, b = league.members[:2]
    await adjust(
        session,
        deduction(league.stage_id, a, -99, decision_uri="https://tribunal.example/decisoes/1"),
        deduction(league.stage_id, b, 99),
    )
    assert sorted(await _in_effect(session, league, 1)) == [-99, 99]


async def test_references_are_checked(session: AsyncSession) -> None:
    league = await make_league(session)
    with pytest.raises(NotStageMemberError):
        await publish(session, adjustments=(deduction(league.stage_id, uuid.uuid4()),))
    with pytest.raises(UnknownReferenceError):
        await publish(session, adjustments=(deduction(uuid.uuid4(), league.members[0]),))
    with pytest.raises(UnknownReferenceError):
        await publish(session, adjustments=(revoke(uuid.uuid4()),))


async def test_adjustment_sources_pass_the_licence_gate(session: AsyncSession) -> None:
    league = await make_league(session)
    first = league.members[0]
    with pytest.raises(MatchValidationError):
        await publish(
            session, adjustments=(deduction(league.stage_id, first),), cause=ReleaseCause.INGESTION
        )
    pending = await synthetic_source(session, slug="fonte-pendente", uses=None)
    record = await observe(session, pending.id, payload=None, checksum="a" * 64)
    with pytest.raises(SourceUsageNotPermittedError):
        await publish(
            session, adjustments=(deduction(league.stage_id, first, source_record_id=record.id),)
        )
    approved = await synthetic_source(session)
    record = await observe(session, approved.id, external_id="decisao-1")
    result = await publish(
        session,
        adjustments=(deduction(league.stage_id, first, source_record_id=record.id),),
        cause=ReleaseCause.INGESTION,
    )
    assert result.release is not None
    assert result.release.version == 1


async def test_concurrent_supersedes_have_one_winner(
    session: AsyncSession, sessions: async_sessionmaker[AsyncSession]
) -> None:
    league = await make_league(session)
    [root] = await adjust(session, deduction(league.stage_id, league.members[0]))
    async with sessions() as first, sessions() as second:
        second_pid = await backend_pid(second)
        await repository.lock_publication(first)
        waiting = asyncio.create_task(publish(second, adjustments=(revoke(root),)))
        await wait_until_waiting_on_lock(session, second_pid)

        won = await publish(first, adjustments=(amend(root, -6),))
        assert won.release is not None
        with pytest.raises(MatchVersionConflictError):
            await waiting
    await session.rollback()
    assert await _in_effect(session, league, 2) == [-6]


# Raw SQL: the database guards hold even without the service.


async def _published_root(session: AsyncSession) -> tuple[League, uuid.UUID]:
    league = await make_league(session)
    [root] = await adjust(session, deduction(league.stage_id, league.members[0]))
    await session.commit()
    return league, root


def _execute_and_commit(
    connection: psycopg.Connection, statement: LiteralString, params: tuple[object, ...]
) -> None:
    connection.execute(statement, params)
    connection.commit()


def _rejected(conninfo: str, statement: LiteralString, params: tuple[object, ...]) -> str:
    with psycopg.connect(conninfo) as connection:
        with pytest.raises(errors.IntegrityError) as caught:
            _execute_and_commit(connection, statement, params)
        connection.rollback()
    return str(caught.value)


_INSERT = (
    "INSERT INTO point_adjustment (stage_id, participation_id, action, points, reason,"
    " effective_on, supersedes_id, dataset_version)"
    " SELECT stage_id, %s, %s, %s, 'raw', '2031-09-02', id, %s FROM point_adjustment"
    " WHERE id = %s"
)


@pytest.mark.parametrize(
    ("statement", "message"),
    [
        ("UPDATE point_adjustment SET points = -1 WHERE id = %s", "immutable"),
        ("DELETE FROM point_adjustment WHERE id = %s", "immutable"),
    ],
)
async def test_adjustments_cannot_be_rewritten(
    session: AsyncSession, migrated_conninfo: str, statement: LiteralString, message: str
) -> None:
    _, root = await _published_root(session)
    assert message in _rejected(migrated_conninfo, statement, (root,))


async def test_the_supersede_trigger_and_lineage_constraints(
    session: AsyncSession, migrated_conninfo: str
) -> None:
    league, root = await _published_root(session)
    a, b = league.members[:2]
    # Same release as the target, then a target from another participant.
    assert "earlier release" in _rejected(migrated_conninfo, _INSERT, (a, "apply", -1, 1, root))
    with psycopg.connect(migrated_conninfo) as connection:
        connection.execute(
            "INSERT INTO dataset_release (version, cause, created_by)"
            " VALUES (2, 'manual', 'test:raw'), (3, 'manual', 'test:raw')"
        )
        connection.commit()
    assert "fk_point_adjustment_supersedes_lineage" in _rejected(
        migrated_conninfo, _INSERT, (b, "apply", -1, 2, root)
    )
    with psycopg.connect(migrated_conninfo) as connection:
        connection.execute(_INSERT, (a, "revoke", None, 2, root))
        connection.commit()
        revoked = connection.execute(
            "SELECT id FROM point_adjustment WHERE supersedes_id = %s", (root,)
        ).fetchone()
    assert revoked is not None
    assert "uq_point_adjustment_supersedes_id" in _rejected(
        migrated_conninfo, _INSERT, (a, "apply", -1, 3, root)
    )
    assert "earlier release" in _rejected(
        migrated_conninfo, _INSERT, (a, "apply", -1, 3, revoked[0])
    )


_ROW = (
    "INSERT INTO point_adjustment (stage_id, participation_id, action, points, slot, reason,"
    " effective_on, dataset_version) VALUES (%s, %s, %s, %s, %s, 'raw', '2031-09-02', 1)"
)


@pytest.mark.parametrize(
    ("action", "points", "slot"),
    [
        ("revoke", None, None),  # a revocation must supersede something
        ("apply", None, None),  # an apply row needs points
        ("revoke", -3, None),  # a revocation has no points
        ("apply", -3, "Slot"),
        ("award", -3, None),
    ],
)
async def test_row_checks(
    session: AsyncSession,
    migrated_conninfo: str,
    action: str,
    points: int | None,
    slot: str | None,
) -> None:
    league, _ = await _published_root(session)
    params = (league.stage_id, league.members[1], action, points, slot)
    assert "ck_point_adjustment_" in _rejected(migrated_conninfo, _ROW, params)
