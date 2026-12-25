"""Database access from Celery tasks (ADR-005 as amended by ADR-027).

A task runs its async work in one ``asyncio.run()`` per invocation; the engine is created
and disposed inside that event loop, so no pooled connection outlives it.
"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession

from futverso.core.config import Settings
from futverso.core.db import create_engine_from_settings


@asynccontextmanager
async def task_session(settings: Settings) -> AsyncGenerator[AsyncSession]:
    """One session on an engine of its own, disposed however the task ends."""
    engine = create_engine_from_settings(settings)
    try:
        async with AsyncSession(bind=engine, expire_on_commit=False) as session:
            yield session
    finally:
        await engine.dispose()
