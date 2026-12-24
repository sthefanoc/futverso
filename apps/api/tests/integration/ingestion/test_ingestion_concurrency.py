"""Concurrent runs of one source and scope (03.1). Deterministic: no sleeps.

The first run is paused inside its provider (an ``asyncio.Event``) while it holds the
scope's advisory lock; ``pg_try_advisory_lock`` makes the second run fail at once, so no
lock wait needs to be observed.
"""

import asyncio

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from futverso.modules.ingestion import reconcile as reconcile_service
from futverso.modules.ingestion.errors import RunInProgressError
from futverso.modules.ingestion.models import RunStatus
from tests.integration.ingestion.builders import (
    GatedProvider,
    counts,
    csv_provider,
    feed_source,
    reconcile,
    sync,
)


async def test_a_second_run_of_the_same_scope_is_refused(
    session: AsyncSession, sessions: async_sessionmaker[AsyncSession]
) -> None:
    source_id = (await feed_source(session)).id
    gated = GatedProvider(csv_provider())
    async with sessions() as first, sessions() as second, sessions() as third:
        running = asyncio.create_task(sync(first, source_id, gated))
        try:
            await gated.entered.wait()  # the first run holds the lock and has a running row
            with pytest.raises(RunInProgressError):
                await sync(second, source_id)
            other_scope = await sync(third, source_id, season_ref="2034")  # in parallel
            assert (other_scope.status, other_scope.records_seen) == (RunStatus.SUCCEEDED, 0)
        finally:
            gated.release.set()  # never leave the first run paused, even on a failure
            report = await running
    assert (report.status, report.records_staged) == (RunStatus.SUCCEEDED, 30)
    assert await counts(session) == {"runs": 2, "staged": 30, "issues": 0, "records": 30}


async def test_a_reconciliation_and_a_sync_of_one_scope_exclude_each_other(
    session: AsyncSession, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """Reconciliation and sync share the scope lock (ADR-023): one fails fast."""
    source_id = (await feed_source(session)).id
    gated = GatedProvider(csv_provider())
    async with sessions() as first, sessions() as second, sessions() as third:
        running = asyncio.create_task(sync(first, source_id, gated))
        try:
            await gated.entered.wait()
            with pytest.raises(RunInProgressError):
                await reconcile(second, source_id)
            other = await reconcile_service.reconcile(
                third, source_id=source_id, season_ref="2034", actor="ingestion:test"
            )  # another scope runs in parallel
            assert other.records == 0
        finally:
            gated.release.set()
            await running
    async with sessions() as again:  # the lock is released: reconciliation proceeds
        assert (await reconcile(again, source_id)).outcomes["unresolved"] == 30
