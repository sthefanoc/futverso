"""The staged payload purge (task 03.8a, ADR-030): the guard, the service, the round trip.

Guards raise SQLSTATE 23000 and CHECKs 23514, each statement in its own transaction.
Fictional data only.
"""

import asyncio
import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta

import psycopg
import pytest
from alembic import command
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from futverso.core.db import create_sessionmaker
from futverso.modules.ingestion.errors import UnknownReferenceError
from futverso.modules.ingestion.models import StagingRecord
from futverso.modules.ingestion.purge import purge_staged_payloads
from futverso.modules.ingestion.synthetic_csv import SyntheticCsvProvider
from futverso.modules.provenance import service as provenance
from futverso.modules.provenance.models import TakedownAction
from futverso.modules.provenance.service import SourceUses
from tests.integration.ingestion.builders import (
    LEAGUE,
    NOW,
    approve,
    feed_source,
    make_world,
    map_refs,
    reconcile,
    sync,
)
from tests.integration.ingestion.test_ingestion_constraints import STAGED, _setup  # pyright: ignore[reportPrivateUsage]
from tests.integration.provenance.test_provenance_constraints import (
    CHECK,
    GUARD,
    _fails,  # pyright: ignore[reportPrivateUsage]
    _one,  # pyright: ignore[reportPrivateUsage]
)
from tests.integration.test_migrations import (
    JOB,
    _alembic_config,  # pyright: ignore[reportPrivateUsage]
    _sync_url,  # pyright: ignore[reportPrivateUsage]
)

UPDATE = "UPDATE staging_record SET {} WHERE id = %s"
PURGE = "normalized_payload = NULL, normalized_payload_purged_at = now()"


@pytest.fixture
def connection(migrated_conninfo: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(migrated_conninfo, autocommit=True) as conn:
        yield conn


def _payload(connection: psycopg.Connection, record: object) -> tuple[object, ...]:
    row = connection.execute(
        "SELECT normalized_payload, normalized_payload_purged_at IS NOT NULL, checksum,"
        " validation_state FROM staging_record WHERE id = %s",
        (record,),
    ).fetchone()
    assert row is not None
    return tuple(row)


def test_the_guard_allows_only_a_one_way_purge(connection: psycopg.Connection) -> None:
    source, record, run = _setup(connection)
    staged = _one(connection, STAGED, run, source, "partida-1", record)
    other = _one(connection, STAGED, run, source, "partida-2", record)
    for change in (
        """normalized_payload = '{"x": 1}'""",  # another payload
        "normalized_payload = NULL",  # a purge without its time
        "normalized_payload_purged_at = now()",  # a purge time with the payload kept
        f"{PURGE}, validation_state = 'blocked'",  # a purge and a state change at once
        f"{PURGE}, checksum = repeat('c', 64)",  # the checksum always stays
    ):
        _fails(connection, GUARD, UPDATE.format(change), staged)
    assert _payload(connection, staged) == ({}, False, "b" * 64, "staged")

    connection.execute(UPDATE.format(PURGE), (staged,))
    assert _payload(connection, staged) == (None, True, "b" * 64, "staged")
    for change in (
        "normalized_payload_purged_at = now()",  # a second purge
        "normalized_payload = '{}'",  # restoring the payload
        "normalized_payload = '{}', normalized_payload_purged_at = NULL",
    ):
        _fails(connection, GUARD, UPDATE.format(change), staged)
    connection.execute(UPDATE.format("validation_state = 'blocked'"), (staged,))  # state rules
    assert _payload(connection, staged) == (None, True, "b" * 64, "blocked")
    _fails(connection, GUARD, "DELETE FROM staging_record WHERE id = %s", other)
    _fails(  # a new record has its payload
        connection,
        CHECK,
        STAGED.replace("'{}'", "NULL"),
        run,
        source,
        "partida-3",
        record,
    )


async def _created_at(session: AsyncSession, source_id: uuid.UUID) -> set[datetime]:
    await session.rollback()
    rows = await session.scalars(
        select(StagingRecord.created_at).where(StagingRecord.source_id == source_id)
    )
    return set(rows)


async def _payloads(session: AsyncSession, source_id: uuid.UUID) -> int:
    await session.rollback()
    count = await session.scalar(
        select(func.count()).where(
            StagingRecord.source_id == source_id, StagingRecord.normalized_payload.is_not(None)
        )
    )
    return count or 0


async def test_purge_reconcile_approve_and_resync(session: AsyncSession) -> None:
    source_id = (await feed_source(session)).id
    other_id = (await feed_source(session, slug="outra-fonte-ficticia")).id
    await sync(session, source_id)
    other = SyntheticCsvProvider(LEAGUE, source_slug="outra-fonte-ficticia", page_size=200)
    await sync(session, other_id, other)
    world = await make_world(session)
    await map_refs(session, source_id, world.keys())
    (staged_at,) = await _created_at(session, source_id)  # one page: one transaction

    with pytest.raises(UnknownReferenceError):
        await purge_staged_payloads(session, source_id=world.season_id, staged_before=NOW)
    assert await purge_staged_payloads(session, source_id=source_id, staged_before=staged_at) == 0
    after = staged_at + timedelta(microseconds=1)
    assert await purge_staged_payloads(session, source_id=source_id, staged_before=after) == 30
    assert await purge_staged_payloads(session, source_id=source_id, staged_before=after) == 0
    assert (await _payloads(session, source_id), await _payloads(session, other_id)) == (0, 30)

    report = await reconcile(session, source_id)
    assert (report.records, report.skipped_purged, sum(report.outcomes.values())) == (30, 30, 0)
    approved = await approve(session, source_id)
    assert (approved.no_op, approved.skipped["purged"]) == (True, 30)

    resynced = await sync(session, source_id)  # the same rows: staged again
    assert (resynced.records_staged, resynced.records_unchanged) == (30, 0)
    report = await reconcile(session, source_id)
    assert (report.skipped_purged, report.outcomes["new"]) == (0, 30)
    assert (await approve(session, source_id)).records_published == 30


async def _populate(url: str) -> None:
    engine = create_async_engine(url, hide_parameters=True)
    try:
        async with create_sessionmaker(engine)() as session:
            source = await feed_source(session, uses=SourceUses(storage=True))
            await sync(session, source.id)
            purged = await purge_staged_payloads(
                session, source_id=source.id, staged_before=NOW.replace(year=2999)
            )
            assert purged == 30
            await provenance.record_takedown(
                session, source_id=source.id, action=TakedownAction.WITHHOLD,
                reason="Pedido fictício", actor="admin:teste",
            )  # fmt: skip
    finally:
        await engine.dispose()


def _counts(url: str) -> tuple[int, ...]:
    engine = create_engine(_sync_url(url))
    try:
        with engine.connect() as connection:
            row = connection.execute(
                text(
                    "SELECT count(*), count(normalized_payload), count(DISTINCT checksum)"
                    " FROM staging_record"
                )
            ).one()
            return tuple(row)
    finally:
        engine.dispose()


def test_the_round_trip_keeps_purged_records(fresh_database_url: str) -> None:
    config = _alembic_config(fresh_database_url)
    command.upgrade(config, "head")
    asyncio.run(_populate(fresh_database_url))
    assert _counts(fresh_database_url) == (30, 0, 30)

    command.downgrade(config, JOB)  # lossy: the takedown rows and purge times go
    assert _counts(fresh_database_url) == (30, 0, 30)

    command.upgrade(config, "head")  # payload-less records are marked purged again
    command.check(config)
    assert _counts(fresh_database_url) == (30, 0, 30)
    engine = create_engine(_sync_url(fresh_database_url))
    try:
        with engine.connect() as connection:
            assert connection.scalar(
                text("SELECT count(*) FROM staging_record WHERE normalized_payload_purged_at"
                     " IS NOT NULL")
            ) == 30  # fmt: skip
            assert connection.scalar(text("SELECT count(*) FROM source_takedown")) == 0
    finally:
        engine.dispose()
