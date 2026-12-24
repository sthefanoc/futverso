"""The 03.4a migration round trip with published records (ADR-024).

Synchronous on purpose, like ``test_migrations``: ``migrations/env.py`` drives the async
engine with ``asyncio.run``; the fictional data is written with its own ``asyncio.run``.
"""

import asyncio

from alembic import command
from sqlalchemy.ext.asyncio import create_async_engine

from futverso.core.db import create_sessionmaker
from tests.integration.ingestion.builders import (
    approve,
    feed_source,
    make_world,
    map_refs,
    reconcile,
    sync,
)
from tests.integration.ingestion.test_reconcile_migration import _states  # pyright: ignore[reportPrivateUsage]
from tests.integration.test_migrations import _alembic_config  # pyright: ignore[reportPrivateUsage]

RECONCILIATION = "1410782612b5"


async def _populate(url: str) -> None:
    engine = create_async_engine(url, hide_parameters=True)
    try:
        async with create_sessionmaker(engine)() as session:
            source_id = (await feed_source(session)).id
            await sync(session, source_id)
            world = await make_world(session)
            await map_refs(session, source_id, world.keys())
            await reconcile(session, source_id)
            assert (await approve(session, source_id)).records_published == 30
    finally:
        await engine.dispose()


def test_the_downgrade_returns_published_records_to_reconciled(fresh_database_url: str) -> None:
    config = _alembic_config(fresh_database_url)
    command.upgrade(config, "head")
    asyncio.run(_populate(fresh_database_url))
    assert _states(fresh_database_url) == {"published": 30}

    command.downgrade(config, RECONCILIATION)
    assert _states(fresh_database_url) == {"reconciled": 30}  # the 03.3a CHECK accepts them

    command.upgrade(config, "head")
    command.check(config)
    assert _states(fresh_database_url) == {"reconciled": 30}
