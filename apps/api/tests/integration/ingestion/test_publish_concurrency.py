"""An approval shares the scope lock of sync and reconciliation (ADR-024). No sleeps.

A sync paused inside its provider holds the scope's advisory lock; an approval of that
scope fails at once (``pg_try_advisory_lock``), one of another scope proceeds.
"""

import asyncio

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from futverso.modules.ingestion import publish
from futverso.modules.ingestion.errors import RunInProgressError
from tests.integration.ingestion.builders import (
    ACTOR,
    UPDATE,
    GatedProvider,
    approve,
    csv_provider,
    feed_source,
    make_world,
    map_refs,
    reconcile,
    states,
    sync,
)


async def test_an_approval_and_a_sync_of_one_scope_exclude_each_other(
    session: AsyncSession, sessions: async_sessionmaker[AsyncSession]
) -> None:
    source_id = (await feed_source(session)).id
    await sync(session, source_id)
    world = await make_world(session)
    await map_refs(session, source_id, world.keys())
    await reconcile(session, source_id)
    gated = GatedProvider(csv_provider(UPDATE))
    async with sessions() as first, sessions() as second, sessions() as third:
        running = asyncio.create_task(sync(first, source_id, gated))
        try:
            await gated.entered.wait()  # the sync holds the scope lock
            with pytest.raises(RunInProgressError):
                await approve(second, source_id)
            other = await publish.approve(
                third, source_id=source_id, season_ref="2034", actor=ACTOR
            )  # another scope runs in parallel
            assert (other.no_op, other.plan["new"]) == (True, 0)
        finally:
            gated.release.set()
            await running
    assert await states(session) == {"reconciled": 30, "staged": 3}  # nothing published
    async with sessions() as again:  # the update is not reconciled yet: refused whole
        report = await reconcile(again, source_id)
        assert report.outcomes["new"] == 30
        assert (await approve(again, source_id)).records_published == 30
