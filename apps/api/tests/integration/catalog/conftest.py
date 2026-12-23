"""A catalog database migrated once per session, truncated after every test.

The database has its own unique name, so ``futverso_test`` (migrated by ``make migrate``
in CI) is never touched. ``TRUNCATE`` does not fire the ruleset row trigger.
"""

import uuid
from collections.abc import AsyncIterator, Iterator

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from futverso.core.db import create_sessionmaker
from tests.integration.conftest import ALEMBIC_INI, libpq_conninfo

TRUNCATE_CATALOG = (
    "TRUNCATE round, stage_membership, stage, participation, venue, season, ruleset, "
    "club_alias, club, competition RESTART IDENTITY CASCADE"
)


@pytest.fixture(scope="session")
def catalog_database_url(database_url: str, database_conninfo: str) -> Iterator[str]:
    name = f"futverso_catalog_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(database_conninfo, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url = make_url(database_url).set(database=name).render_as_string(hide_password=False)
    try:
        # Synchronous on purpose: migrations/env.py runs its own event loop.
        config = Config(str(ALEMBIC_INI))
        config.attributes["database_url"] = url
        config.attributes["configure_logger"] = False
        command.upgrade(config, "head")
        yield url
    finally:
        with psycopg.connect(database_conninfo, autocommit=True) as admin:
            admin.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
            )


@pytest.fixture
def catalog_conninfo(catalog_database_url: str) -> Iterator[str]:
    conninfo = libpq_conninfo(make_url(catalog_database_url))
    yield conninfo
    with psycopg.connect(conninfo, autocommit=True) as connection:
        connection.execute(TRUNCATE_CATALOG)


@pytest.fixture
async def session(catalog_database_url: str, catalog_conninfo: str) -> AsyncIterator[AsyncSession]:
    del catalog_conninfo  # requested for its truncate-after-test teardown
    engine = create_async_engine(catalog_database_url, hide_parameters=True)
    try:
        async with create_sessionmaker(engine)() as db_session:
            yield db_session
    finally:
        await engine.dispose()
