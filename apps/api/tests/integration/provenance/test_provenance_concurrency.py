"""A licence review and a publication serialize on the source row (deterministic, no sleeps).

One side takes its lock in an open transaction; the other is started and the test waits
until PostgreSQL reports it waiting on a lock; then the first side finishes and commits.
"""

import asyncio
import uuid
from collections.abc import Coroutine
from datetime import date
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from futverso.modules.matches.models import MatchRevision, ReleaseCause
from futverso.modules.matches.service import NewMatch
from futverso.modules.provenance import public, repository, service
from futverso.modules.provenance.errors import SourceUsageNotPermittedError
from futverso.modules.provenance.models import LicenceStatus, Source
from tests.integration.locks import backend_pid, wait_until_waiting_on_lock
from tests.integration.matches.builders import OBSERVED, make_league, publish, scheduled
from tests.integration.provenance.builders import observe, synthetic_source


async def _setup(session: AsyncSession) -> tuple[NewMatch, uuid.UUID, uuid.UUID]:
    league = await make_league(session)
    source_id = (await synthetic_source(session)).id
    record_id = (await observe(session, source_id)).id
    change = NewMatch(
        stage_id=league.stage_id, home_participation_id=league.members[0],
        away_participation_id=league.members[1], state=scheduled(), observed_at=OBSERVED,
        source_record_id=record_id,
    )  # fmt: skip
    return change, source_id, record_id


def _reject(session: AsyncSession, source_id: uuid.UUID) -> Coroutine[Any, Any, Source]:
    return service.review_source_terms(
        session, source_id=source_id, status=LicenceStatus.REJECTED,
        reviewed_by="admin:licencas", reviewed_on=date(2031, 8, 10),
    )  # fmt: skip


async def _state(session: AsyncSession, source_id: uuid.UUID) -> tuple[str | None, int]:
    await session.rollback()
    status = await session.scalar(select(Source.licence_status).where(Source.id == source_id))
    revisions = list(await session.scalars(select(MatchRevision.source_record_id)))
    return status, len(revisions)


async def test_a_review_waits_for_a_publication_in_flight(
    session: AsyncSession, sessions: async_sessionmaker[AsyncSession]
) -> None:
    change, source_id, record_id = await _setup(session)
    async with sessions() as publisher, sessions() as reviewer:
        reviewer_pid = await backend_pid(reviewer)
        locked = await public.lock_publishable_records(publisher, [record_id])  # FOR SHARE
        assert locked[record_id].publishable
        waiting = asyncio.create_task(_reject(reviewer, source_id))
        await wait_until_waiting_on_lock(session, reviewer_pid)

        result = await publish(publisher, change, cause=ReleaseCause.INGESTION)
        assert result.release is not None
        await waiting

    assert await _state(session, source_id) == (LicenceStatus.REJECTED, 1)


async def test_a_publication_waits_for_a_review_and_sees_it(
    session: AsyncSession, sessions: async_sessionmaker[AsyncSession]
) -> None:
    change, source_id, _ = await _setup(session)
    async with sessions() as reviewer, sessions() as publisher:
        publisher_pid = await backend_pid(publisher)
        assert await repository.lock_source(reviewer, source_id, share=False) is not None
        waiting = asyncio.create_task(publish(publisher, change, cause=ReleaseCause.INGESTION))
        await wait_until_waiting_on_lock(session, publisher_pid)

        await _reject(reviewer, source_id)
        with pytest.raises(SourceUsageNotPermittedError):  # re-read after the lock: rejected
            await waiting

    assert await _state(session, source_id) == (LicenceStatus.REJECTED, 0)
