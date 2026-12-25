"""Certify and revoke a season's coverage (task 03.5b, ADR-026).

Each command runs in one transaction under two transaction-level advisory locks, taken
in this order: the season's certification lock (two certifications of one season never
interleave) and the publication lock (no release commits between the report the actor
pinned and the row recorded, so the certified data version is the one checked).

``certify`` records a ``certify`` row and a ``source_coverage`` snapshot per source,
only when the report's checksum is the one the actor read (``REPORT_STALE``) and the
season is ready (``COVERAGE_NOT_CERTIFIABLE``). Certifying a certified season records
nothing (``already_certified``). ``revoke`` records a ``revoke`` row over the latest
certification, lapsed or not (``NOT_CERTIFIED`` when there is none). Every outcome ends
the transaction (a commit, or a rollback when nothing is written), so the locks are never
held past the command.
"""

import uuid
from dataclasses import dataclass, replace
from typing import NoReturn

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.coverage.errors import (
    CONSTRAINT_ERRORS,
    NotCertifiableError,
    NotCertifiedError,
    ReportStaleError,
)
from futverso.modules.coverage.models import (
    CertificationAction,
    SeasonCertification,
    SourceCoverage,
)
from futverso.modules.coverage.rules import CertificationState, ReasonCode
from futverso.modules.coverage.service import CertificationFact, CoverageReport, season_coverage
from futverso.modules.matches import public as matches

_SEASON_LOCK = "SELECT pg_advisory_xact_lock(hashtextextended(:name, 0))"


@dataclass(frozen=True, slots=True)
class CertificationOutcome:
    report: CoverageReport  # as of the command, the new row applied
    recorded: bool  # False when the season was already certified


async def _locked_report(session: AsyncSession, season_id: uuid.UUID) -> CoverageReport:
    await session.execute(text(_SEASON_LOCK), {"name": f"coverage:season:{season_id}"})
    await matches.lock_publication(session)
    try:
        return await season_coverage(session, season_id)
    except BaseException:
        await session.rollback()  # releases the locks
        raise


async def _refuse(session: AsyncSession, error: Exception) -> NoReturn:
    """Ends the transaction (writes nothing, releases the locks), then raises ``error``."""
    await session.rollback()
    raise error


async def _record(
    session: AsyncSession, report: CoverageReport, row: SeasonCertification
) -> CoverageReport:
    try:
        session.add(row)
        await session.flush()  # RETURNING id, seq, created_at (eager defaults)
        if row.action == CertificationAction.CERTIFY:
            session.add_all(
                SourceCoverage(
                    certification_id=row.id,
                    source_id=use.id,
                    licence_status=use.licence_status,
                    fixtures_observed=len(use.fixtures),
                    scores_observed=len(use.scores),
                    last_published_at=use.last_published_at,
                )
                for use in report.sources
            )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        known = CONSTRAINT_ERRORS.get(str(constraint))
        if known is None:
            raise
        raise type(known)(known.detail) from None
    latest = CertificationFact(
        row.id, row.action, row.data_version, row.report_checksum, row.note, row.actor,
        row.created_at,
    )  # fmt: skip
    return replace(report, latest=latest)


async def certify(
    session: AsyncSession,
    season_id: uuid.UUID,
    *,
    expected_checksum: str,
    note: str,
    actor: str,
) -> CertificationOutcome:
    """Certify the season's coverage as of the report whose checksum the actor read.

    Raises:
        NotFoundError: the season does not exist.
        ReportStaleError: the report's checksum is no longer ``expected_checksum``.
        NotCertifiableError: the season has a reason other than ``NOT_CERTIFIED``.
    """
    report = await _locked_report(session, season_id)
    if report.checksum() != expected_checksum:
        await _refuse(session, ReportStaleError())
    if report.certification == CertificationState.CERTIFIED:
        await session.rollback()  # nothing to record; releases the locks
        return CertificationOutcome(report, recorded=False)
    if not report.assessment.ready_for_certification:
        reasons = tuple(
            reason.code.value
            for reason in report.assessment.reasons
            if reason.code != ReasonCode.NOT_CERTIFIED
        )
        await _refuse(session, NotCertifiableError(reasons))
    row = SeasonCertification(
        season_id=season_id,
        action=CertificationAction.CERTIFY,
        data_version=report.data_version,
        report_checksum=expected_checksum,
        note=note,
        actor=actor,
    )
    return CertificationOutcome(await _record(session, report, row), recorded=True)


async def revoke(
    session: AsyncSession, season_id: uuid.UUID, *, note: str, actor: str
) -> CertificationOutcome:
    """Withdraw the season's latest certification, lapsed or not.

    Raises:
        NotFoundError: the season does not exist.
        NotCertifiedError: the season was never certified, or is revoked already.
    """
    report = await _locked_report(session, season_id)
    if report.certification in {CertificationState.NONE, CertificationState.REVOKED}:
        await _refuse(session, NotCertifiedError())
    row = SeasonCertification(
        season_id=season_id,
        action=CertificationAction.REVOKE,
        data_version=report.data_version,
        note=note,
        actor=actor,
    )
    return CertificationOutcome(await _record(session, report, row), recorded=True)
