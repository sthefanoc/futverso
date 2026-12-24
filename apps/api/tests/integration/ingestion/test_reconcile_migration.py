"""The 03.3a migration round trip with reconciled and quarantined records (ADR-023).

Synchronous on purpose, like ``test_migrations``: ``migrations/env.py`` drives the async
engine with ``asyncio.run``; the fictional data is written with its own ``asyncio.run``.
"""

import asyncio

from alembic import command
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import create_async_engine

from futverso.core.db import create_sessionmaker
from tests.integration.ingestion.builders import (
    CLUBS,
    feed_source,
    make_world,
    map_refs,
    reconcile,
    sync,
)
from tests.integration.test_migrations import (
    INGESTION,
    _alembic_config,  # pyright: ignore[reportPrivateUsage]
    _sync_url,  # pyright: ignore[reportPrivateUsage]
)

HEAD = "1410782612b5"


async def _populate(url: str) -> None:
    """20 records reconciled, 10 quarantined (one club only proposed)."""
    engine = create_async_engine(url, hide_parameters=True)
    try:
        async with create_sessionmaker(engine)() as session:
            source_id = (await feed_source(session)).id
            await sync(session, source_id)
            world = await make_world(session)
            await map_refs(session, source_id, world.keys(), proposed_only=frozenset(CLUBS[:1]))
            report = await reconcile(session, source_id)
            assert (report.outcomes["new"], report.outcomes["unresolved"]) == (20, 10)
    finally:
        await engine.dispose()


def _states(url: str) -> dict[str, int]:
    engine = create_engine(_sync_url(url))
    try:
        with engine.connect() as connection:
            rows = connection.execute(
                text("SELECT validation_state, count(*) FROM staging_record GROUP BY 1")
            )
            return {state: count for state, count in rows}
    finally:
        engine.dispose()


def test_the_downgrade_returns_reconciled_records_to_staged(fresh_database_url: str) -> None:
    config = _alembic_config(fresh_database_url)
    command.upgrade(config, HEAD)
    asyncio.run(_populate(fresh_database_url))
    assert _states(fresh_database_url) == {"reconciled": 20, "quarantined": 10}

    command.downgrade(config, INGESTION)
    assert _states(fresh_database_url) == {"staged": 30}  # the 03.1 CHECK accepts them

    command.upgrade(config, HEAD)
    command.check(config)
    assert _states(fresh_database_url) == {"staged": 30}
