"""Lock choreography for deterministic concurrency tests (no sleeps)."""

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

MAX_POLLS = 10_000


async def backend_pid(session: AsyncSession) -> int:
    pid = await session.scalar(text("SELECT pg_backend_pid()"))
    assert isinstance(pid, int)
    return pid


async def wait_until_waiting_on_lock(observer: AsyncSession, pid: int) -> None:
    """Polls until ``pid`` waits on a lock; each poll is a fresh statistics snapshot."""
    for _ in range(MAX_POLLS):
        await observer.rollback()  # pg_stat_activity is snapshotted per transaction
        event = await observer.scalar(
            text("SELECT wait_event_type FROM pg_stat_activity WHERE pid = :pid"), {"pid": pid}
        )
        if event == "Lock":
            return
    pytest.fail("the session never waited on a lock")
