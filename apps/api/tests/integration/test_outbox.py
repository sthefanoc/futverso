"""Transactional outbox (ADR-020): the library functions, the guard and the release event."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, LiteralString

import psycopg
import pytest
from psycopg import errors
from sqlalchemy import func, select, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from futverso.core import events
from futverso.core.events import OutboxEvent
from futverso.modules.matches import service
from futverso.modules.matches.models import DatasetRelease, MatchRevision, PointAdjustment
from tests.integration.matches.builders import (
    OBSERVED,
    create_match,
    deduction,
    finished,
    make_league,
    publish,
    scheduled,
    update,
)

NOW = datetime(2031, 9, 1, 12, 0, tzinfo=UTC)


async def _enqueue(session: AsyncSession, count: int, *, due: datetime = NOW) -> list[uuid.UUID]:
    ids: list[uuid.UUID] = []
    for index in range(count):
        event = await events.enqueue(
            session,
            event_type="test.happened",
            aggregate_type="test",
            aggregate_id=str(index),
            payload={"index": index},
        )
        event.next_attempt_at = due + timedelta(seconds=index)
        ids.append(event.id)
    await session.commit()
    return ids


async def _count(session: AsyncSession, model: type[Any]) -> int:
    return await session.scalar(select(func.count()).select_from(model)) or 0


async def test_claim_returns_due_undelivered_events_in_order(session: AsyncSession) -> None:
    first, second, third = await _enqueue(session, 3)
    assert await events.mark_delivered(session, first, now=NOW)
    await session.commit()

    claimed = await events.claim_pending(session, limit=10, now=NOW + timedelta(seconds=1))
    assert [event.id for event in claimed] == [second]  # third is not due yet
    claimed = await events.claim_pending(session, limit=1, now=NOW + timedelta(hours=1))
    assert [event.id for event in claimed] == [second]
    await session.rollback()
    assert third not in {e.id for e in await events.claim_pending(session, limit=5, now=NOW)}


async def test_mark_failed_counts_attempts_and_reschedules(session: AsyncSession) -> None:
    [event_id] = await _enqueue(session, 1)
    later = NOW + timedelta(minutes=5)
    assert await events.mark_failed(session, event_id, error_code="CONSUMER_DOWN", retry_at=later)
    assert await events.mark_failed(session, event_id, error_code="TIMEOUT", retry_at=later)
    await session.commit()
    event = await session.get(OutboxEvent, event_id, populate_existing=True)
    assert event is not None
    assert (event.attempts, event.last_error, event.next_attempt_at) == (2, "TIMEOUT", later)
    assert await events.claim_pending(session, limit=5, now=NOW) == []

    assert await events.mark_delivered(session, event_id, now=later)
    assert not await events.mark_delivered(session, event_id, now=later)
    assert not await events.mark_failed(session, event_id, error_code="X", retry_at=later)
    assert not await events.mark_delivered(session, uuid.uuid4(), now=later)


async def test_invalid_arguments_are_refused(session: AsyncSession) -> None:
    [event_id] = await _enqueue(session, 1)
    with pytest.raises(ValueError, match="limit"):
        await events.claim_pending(session, limit=0, now=NOW)
    with pytest.raises(ValueError, match="error_code"):
        await events.mark_failed(session, event_id, error_code="a message", retry_at=NOW)


async def test_concurrent_claims_are_disjoint(
    session: AsyncSession, sessions: async_sessionmaker[AsyncSession]
) -> None:
    ids = await _enqueue(session, 5)
    async with sessions() as first, sessions() as second:
        mine = await events.claim_pending(first, limit=2, now=NOW + timedelta(minutes=1))
        # SKIP LOCKED: the second relay does not wait for the first one's open transaction.
        theirs = await events.claim_pending(second, limit=10, now=NOW + timedelta(minutes=1))
        assert [e.id for e in mine] == ids[:2]
        assert [e.id for e in theirs] == ids[2:]
        await first.rollback()
        await second.rollback()


async def test_the_claim_query_uses_the_pending_index(session: AsyncSession) -> None:
    await _enqueue(session, 3)
    statement = events.claim_query(limit=10, now=NOW).compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
    )
    await session.execute(text("SET LOCAL enable_seqscan = off"))
    plan = "\n".join(await session.scalars(text(f"EXPLAIN {statement}")))
    await session.rollback()
    assert events.PENDING_INDEX in plan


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


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE outbox_event SET payload = '{}' WHERE id = %s",
        "UPDATE outbox_event SET event_type = 'test.other' WHERE id = %s",
        "UPDATE outbox_event SET attempts = 0 WHERE id = %s",
        "UPDATE outbox_event SET delivered_at = NULL WHERE id = %s",
        "UPDATE outbox_event SET delivered_at = now() WHERE id = %s",
    ],
)
async def test_a_delivered_event_cannot_be_rewritten(
    session: AsyncSession, migrated_conninfo: str, statement: LiteralString
) -> None:
    [event_id] = await _enqueue(session, 1)
    await events.mark_failed(session, event_id, error_code="TIMEOUT", retry_at=NOW)
    await events.mark_delivered(session, event_id, now=NOW)
    await session.commit()
    assert "delivery state" in _rejected(migrated_conninfo, statement, (event_id,))


async def test_only_a_delivered_event_can_be_deleted(
    session: AsyncSession, migrated_conninfo: str
) -> None:
    waiting, done = await _enqueue(session, 2)
    await events.mark_delivered(session, done, now=NOW)
    await session.commit()
    statement: LiteralString = "DELETE FROM outbox_event WHERE id = %s"
    assert "undelivered" in _rejected(migrated_conninfo, statement, (waiting,))
    with psycopg.connect(migrated_conninfo) as connection:
        _execute_and_commit(connection, statement, (done,))
    assert await _count(session, OutboxEvent) == 1


async def test_a_rolled_back_enqueue_leaves_no_event(session: AsyncSession) -> None:
    await events.enqueue(
        session, event_type="test.happened", aggregate_type="test", aggregate_id="1", payload={}
    )
    await session.rollback()
    assert await _count(session, OutboxEvent) == 0


# The data.changed event of publish_release.


async def test_each_release_enqueues_one_data_changed_event(session: AsyncSession) -> None:
    league = await make_league(session)
    a, b = league.members[:2]
    match_id = await create_match(session, league.stage_id, a, b)
    await publish(
        session, update(match_id, 1, finished(1, 0)), adjustments=(deduction(league.stage_id, b),)
    )
    rows = (await session.scalars(select(OutboxEvent).order_by(OutboxEvent.dataset_version))).all()
    assert [(e.event_type, e.aggregate_type, e.aggregate_id) for e in rows] == [
        ("data.changed", "dataset_release", "1"),
        ("data.changed", "dataset_release", "2"),
    ]
    assert rows[1].dataset_version == 2
    assert rows[1].payload == {
        "schema_version": 1,
        "dataset_version": 2,
        "cause": "manual",
        "stage_ids": [str(league.stage_id)],
        "match_revisions": 1,
        "point_adjustments": 1,
    }
    assert rows[0].payload["match_revisions"] == 1
    assert rows[0].payload["point_adjustments"] == 0
    assert (rows[1].attempts, rows[1].delivered_at) == (0, None)

    no_op = await publish(session, update(match_id, 2, finished(1, 0)))
    assert no_op.release is None
    assert await _count(session, OutboxEvent) == await _count(session, DatasetRelease) == 2


async def test_a_failed_publication_leaves_no_event(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    league = await make_league(session)
    a, b, c, d = league.members
    written = 0
    original = service._write  # pyright: ignore[reportPrivateUsage]

    async def fail_on_second(*args: Any) -> uuid.UUID:
        nonlocal written
        written += 1
        if written == 2:
            raise RuntimeError("simulated failure")
        return await original(*args)

    monkeypatch.setattr(service, "_write", fail_on_second)
    with pytest.raises(RuntimeError, match="simulated failure"):
        await publish(
            session,
            *(
                service.NewMatch(
                    stage_id=league.stage_id,
                    home_participation_id=home,
                    away_participation_id=away,
                    state=scheduled(),
                    observed_at=OBSERVED,
                )
                for home, away in ((a, b), (c, d))
            ),
            adjustments=(deduction(league.stage_id, a),),
        )
    assert written == 2
    for model in (DatasetRelease, MatchRevision, PointAdjustment, OutboxEvent):
        assert await _count(session, model) == 0, model
