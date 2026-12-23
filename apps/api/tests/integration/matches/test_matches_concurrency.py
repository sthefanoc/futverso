"""Concurrent publishers serialize on the publication lock (deterministic, no sleeps).

Publisher A holds the lock in an open transaction; publisher B is started and the test
waits until PostgreSQL reports B waiting on a lock; then A publishes and commits.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from futverso.core.db import create_sessionmaker
from futverso.modules.matches import repository
from futverso.modules.matches.errors import MatchVersionConflictError
from futverso.modules.matches.models import DatasetRelease, MatchStatus
from tests.integration.matches.builders import (
    POSTPONED,
    League,
    create_match,
    finished,
    make_league,
    publish,
    update,
)

MAX_POLLS = 10_000


@pytest.fixture
async def sessions(migrated_database_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(migrated_database_url, hide_parameters=True)
    try:
        yield create_sessionmaker(engine)
    finally:
        await engine.dispose()


async def _pid(session: AsyncSession) -> int:
    pid = await session.scalar(text("SELECT pg_backend_pid()"))
    assert isinstance(pid, int)
    return pid


async def _wait_until_waiting_on_lock(observer: AsyncSession, pid: int) -> None:
    """Polls until ``pid`` waits on a lock; each poll is a fresh statistics snapshot."""
    for _ in range(MAX_POLLS):
        await observer.rollback()  # pg_stat_activity is snapshotted per transaction
        event = await observer.scalar(
            text("SELECT wait_event_type FROM pg_stat_activity WHERE pid = :pid"), {"pid": pid}
        )
        if event == "Lock":
            return
    pytest.fail("the second publisher never waited on the publication lock")


async def _releases(session: AsyncSession) -> list[int]:
    await session.rollback()
    rows = await session.scalars(select(DatasetRelease.version).order_by(DatasetRelease.version))
    return list(rows)


async def _setup(session: AsyncSession) -> tuple[League, uuid.UUID]:
    league = await make_league(session)
    match_id = await create_match(session, league.stage_id, league.members[0], league.members[1])
    return league, match_id


async def test_a_waiting_publisher_sees_the_committed_version(
    session: AsyncSession, sessions: async_sessionmaker[AsyncSession]
) -> None:
    _, match_id = await _setup(session)
    async with sessions() as first, sessions() as second:
        second_pid = await _pid(second)
        await repository.lock_publication(first)
        waiting = asyncio.create_task(publish(second, update(match_id, 1, POSTPONED)))
        await _wait_until_waiting_on_lock(session, second_pid)

        result = await publish(first, update(match_id, 1, finished(1, 0)))
        assert result.release is not None
        with pytest.raises(MatchVersionConflictError):
            await waiting

    assert await _releases(session) == [1, 2]


async def test_concurrent_releases_are_gapless_in_commit_order(
    session: AsyncSession, sessions: async_sessionmaker[AsyncSession]
) -> None:
    league, match_id = await _setup(session)
    c, d = league.members[2:]
    async with sessions() as first, sessions() as second:
        second_pid = await _pid(second)
        await repository.lock_publication(first)
        waiting = asyncio.create_task(create_match(second, league.stage_id, c, d))
        await _wait_until_waiting_on_lock(session, second_pid)

        await publish(first, update(match_id, 1, POSTPONED))
        created = await waiting

    assert await _releases(session) == [1, 2, 3]
    await session.rollback()
    rows = await session.execute(
        text("SELECT id, current_version, status FROM match ORDER BY created_at")
    )
    assert {row.id: (row.current_version, row.status) for row in rows} == {
        match_id: (2, MatchStatus.POSTPONED),
        created: (1, MatchStatus.SCHEDULED),
    }
