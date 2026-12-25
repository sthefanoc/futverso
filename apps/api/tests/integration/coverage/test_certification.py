"""Edition certification (task 03.5b, ADR-026): certify, lapse, revoke and the guards of
the append-only tables. Fictional data only."""

import asyncio
import dataclasses
import uuid
from datetime import date

import pytest
from alembic import command
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from futverso.core.db import create_sessionmaker
from futverso.core.errors import NotFoundError
from futverso.modules.coverage import certification
from futverso.modules.coverage.errors import (
    CertificationConflictError,
    NotCertifiableError,
    NotCertifiedError,
    ReportStaleError,
)
from futverso.modules.coverage.models import SeasonCertification, SourceCoverage
from futverso.modules.coverage.service import season_coverage
from futverso.modules.matches.repository import PUBLICATION_LOCK_KEY
from futverso.modules.provenance import service as provenance
from futverso.modules.provenance.models import LicenceStatus, Source
from tests.integration.coverage.test_coverage_service import _seasons  # pyright: ignore[reportPrivateUsage]
from tests.integration.test_migrations import _alembic_config, _tables  # pyright: ignore[reportPrivateUsage]

ACTOR = "cli:ops"


async def _checksum(session: AsyncSession, season_id: uuid.UUID) -> str:
    return (await season_coverage(session, season_id)).checksum()


async def _count(session: AsyncSession, model: type[object]) -> int:
    return int(await session.scalar(select(func.count()).select_from(model)) or 0)


async def test_certify_is_pinned_idempotent_and_snapshots_the_sources(
    session: AsyncSession, sessions: async_sessionmaker[AsyncSession]
) -> None:
    seasons = await _seasons(session)
    season_id = seasons["2031"]
    pinned = await _checksum(session, season_id)

    with pytest.raises(ReportStaleError):
        await certification.certify(
            session, season_id, expected_checksum="0" * 64, note="Checked", actor=ACTOR
        )
    with pytest.raises(NotFoundError):
        await certification.certify(
            session, uuid.uuid4(), expected_checksum=pinned, note="Checked", actor=ACTOR
        )

    outcome = await certification.certify(
        session, season_id, expected_checksum=pinned, note="Checked by hand", actor=ACTOR
    )
    assert outcome.recorded
    report = outcome.report.as_dict()
    assert (report["status"], report["reasons"]) == ("complete", [])
    assert report["report_checksum"] == pinned  # certifying does not change the checksum
    assert report["certification"]["state"] == "certified"
    assert report["certification"]["data_version"] == 6
    assert outcome.report.summary()["certification"] == "certified"

    # Read back: the same view, and one snapshot row per source.
    again = (await season_coverage(session, season_id)).as_dict()
    assert again == report
    [snapshot] = (await session.scalars(select(SourceCoverage))).all()
    assert (snapshot.fixtures_observed, snapshot.scores_observed) == (380, 380)
    assert snapshot.licence_status == "approved"

    # A second certification of the same data records nothing.
    repeat = await certification.certify(
        session, season_id, expected_checksum=pinned, note="Again", actor=ACTOR
    )
    assert not repeat.recorded
    assert await _publication_lock_free(sessions)
    assert await _count(session, SeasonCertification) == 1


async def _publication_lock_free(sessions: async_sessionmaker[AsyncSession]) -> bool:
    async with sessions() as other:
        free = await other.scalar(
            text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": PUBLICATION_LOCK_KEY}
        )
        await other.rollback()
        return bool(free)


async def test_a_season_that_is_not_ready_is_not_certified(
    session: AsyncSession, sessions: async_sessionmaker[AsyncSession]
) -> None:
    seasons = await _seasons(session)
    pinned = await _checksum(session, seasons["2033"])
    with pytest.raises(NotCertifiableError) as exc:
        await certification.certify(
            session, seasons["2033"], expected_checksum=pinned, note="Too early", actor=ACTOR
        )
    assert exc.value.reasons == ("SEASON_NOT_COMPLETED", "FIXTURES_INCOMPLETE", "SCORES_INCOMPLETE")
    assert await _publication_lock_free(sessions)  # the refusal ended the transaction
    assert await _count(session, SeasonCertification) == 0


async def test_a_licence_change_lapses_and_revoke_withdraws(session: AsyncSession) -> None:
    seasons = await _seasons(session)
    season_id = seasons["2031"]
    with pytest.raises(NotCertifiedError):
        await certification.revoke(session, season_id, note="Nothing yet", actor=ACTOR)

    pinned = await _checksum(session, season_id)
    await certification.certify(
        session, season_id, expected_checksum=pinned, note="Checked", actor=ACTOR
    )
    source = await session.scalar(select(Source).where(Source.slug == "futverso-demo"))
    assert source is not None
    await provenance.review_source_terms(
        session, source_id=source.id, status=LicenceStatus.REJECTED, reviewed_by=ACTOR,
        reviewed_on=date(2031, 12, 1),
    )  # fmt: skip
    lapsed = (await season_coverage(session, season_id)).as_dict()
    assert (lapsed["status"], lapsed["certification"]["state"]) == ("blocked", "lapsed")
    assert "NOT_CERTIFIED" in [r["code"] for r in lapsed["reasons"]]

    revoked = await certification.revoke(session, season_id, note="Licence withdrawn", actor=ACTOR)
    state = revoked.report.certification_dict()
    assert (state["state"], state["action"], state["report_checksum"]) == (
        "revoked",
        "revoke",
        None,
    )
    with pytest.raises(NotCertifiedError):
        await certification.revoke(session, season_id, note="Again", actor=ACTOR)
    assert await _count(session, SeasonCertification) == 2
    assert await _count(session, SourceCoverage) == 1  # a revocation snapshots nothing


async def test_concurrent_certifications_record_one_row(
    session: AsyncSession, sessions: async_sessionmaker[AsyncSession]
) -> None:
    seasons = await _seasons(session)
    pinned = await _checksum(session, seasons["2031"])
    await session.commit()

    async def certify() -> bool:
        async with sessions() as other:
            outcome = await certification.certify(
                other, seasons["2031"], expected_checksum=pinned, note="Race", actor=ACTOR
            )
            return outcome.recorded

    assert sorted(await asyncio.gather(certify(), certify())) == [False, True]
    assert await _count(session, SeasonCertification) == 1


async def test_the_tables_are_append_only(session: AsyncSession) -> None:
    seasons = await _seasons(session)
    pinned = await _checksum(session, seasons["2031"])
    outcome = await certification.certify(
        session, seasons["2031"], expected_checksum=pinned, note="Checked", actor=ACTOR
    )
    assert outcome.report.latest is not None
    row_id = outcome.report.latest.id
    statements = (
        ("UPDATE season_certification SET note = 'changed' WHERE id = :id", {"id": row_id}),
        ("DELETE FROM season_certification WHERE id = :id", {"id": row_id}),
        ("UPDATE source_coverage SET scores_observed = 0", {}),
        ("DELETE FROM source_coverage", {}),
    )
    for statement, params in statements:
        with pytest.raises(DBAPIError) as exc:
            await session.execute(text(statement), params)
        assert getattr(exc.value.orig, "sqlstate", None) == "23000"
        await session.rollback()

    revoked = await certification.revoke(session, seasons["2031"], note="Withdrawn", actor=ACTOR)
    assert revoked.report.latest is not None
    source_id = await session.scalar(select(Source.id))
    with pytest.raises(DBAPIError) as exc:
        await session.execute(
            text(
                "INSERT INTO source_coverage (certification_id, source_id, licence_status,"
                " fixtures_observed, scores_observed, last_published_at)"
                " VALUES (:cert, :source, 'approved', 1, 1, now())"
            ),
            {"cert": revoked.report.latest.id, "source": source_id},
        )
    assert getattr(exc.value.orig, "sqlstate", None) == "23000"
    await session.rollback()


PUBLICATION = "31242df169d0"


async def _populate(url: str) -> None:
    engine = create_async_engine(url, hide_parameters=True)
    try:
        async with create_sessionmaker(engine)() as session:
            seasons = await _seasons(session)
            pinned = await _checksum(session, seasons["2031"])
            await certification.certify(
                session, seasons["2031"], expected_checksum=pinned, note="Checked", actor=ACTOR
            )
            await certification.revoke(session, seasons["2031"], note="Withdrawn", actor=ACTOR)
    finally:
        await engine.dispose()


def test_the_migration_round_trips_with_certifications(fresh_database_url: str) -> None:
    config = _alembic_config(fresh_database_url)
    command.upgrade(config, "head")
    asyncio.run(_populate(fresh_database_url))

    command.downgrade(config, PUBLICATION)
    assert not _tables(fresh_database_url) & {"season_certification", "source_coverage"}

    command.upgrade(config, "head")
    command.check(config)
    assert {"season_certification", "source_coverage"} <= _tables(fresh_database_url)


async def test_a_vanished_source_is_a_conflict(session: AsyncSession) -> None:
    seasons = await _seasons(session)
    report = await season_coverage(session, seasons["2031"])
    gone = dataclasses.replace(report.sources[0], id=uuid.uuid4())
    row = SeasonCertification(
        season_id=seasons["2031"], action="certify", data_version=report.data_version,
        report_checksum=report.checksum(), note="Checked", actor=ACTOR,
    )  # fmt: skip
    with pytest.raises(CertificationConflictError):
        await certification._record(  # pyright: ignore[reportPrivateUsage]
            session, dataclasses.replace(report, sources=(gone,)), row
        )
    assert await _count(session, SeasonCertification) == 0
