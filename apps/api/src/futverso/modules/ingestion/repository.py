"""Ingestion persistence. Flushes, never commits: the service owns the transactions."""

import uuid
from collections.abc import Iterable, Sequence

from sqlalchemy import Row, and_, or_, select, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.ingestion.contract import IssueCode
from futverso.modules.ingestion.models import (
    IngestionIssue,
    IngestionRun,
    IssueResolution,
    IssueSeverity,
    RecordType,
    RunStatus,
    StagingReconciliation,
    StagingRecord,
    ValidationState,
)


async def lock_run(session: AsyncSession, run_id: uuid.UUID) -> IngestionRun | None:
    return await session.scalar(
        select(IngestionRun)
        .where(IngestionRun.id == run_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def running_runs(
    session: AsyncSession, source_id: uuid.UUID, scope: str
) -> Sequence[IngestionRun]:
    result = await session.scalars(
        select(IngestionRun)
        .where(
            IngestionRun.source_id == source_id,
            IngestionRun.scope == scope,
            IngestionRun.status == RunStatus.RUNNING,
        )
        .with_for_update()
    )
    return result.all()


async def latest_staged(
    session: AsyncSession, source_id: uuid.UUID, external_ids: Sequence[str]
) -> dict[str, StagingRecord]:
    """The latest staged record of each external id (index ``ix_staging_record_latest``)."""
    if not external_ids:
        return {}
    result = await session.scalars(
        select(StagingRecord)
        .ext(distinct_on(StagingRecord.external_id))
        .where(
            StagingRecord.source_id == source_id,
            StagingRecord.record_type == RecordType.MATCH,
            StagingRecord.external_id.in_(set(external_ids)),
        )
        .order_by(StagingRecord.external_id, StagingRecord.staged_seq.desc())
    )
    return {record.external_id: record for record in result}


async def block(session: AsyncSession, record_id: uuid.UUID) -> None:
    await session.execute(
        update(StagingRecord)
        .where(StagingRecord.id == record_id)
        .values(validation_state=ValidationState.BLOCKED)
        .execution_options(synchronize_session=False)
    )


async def mark_published(session: AsyncSession, versions: dict[uuid.UUID, int]) -> None:
    """Publishes each reconciled record at its version (ADR-024); others are left alone."""
    for version in sorted(set(versions.values())):
        ids = [record_id for record_id, v in versions.items() if v == version]
        await session.execute(
            update(StagingRecord)
            .where(
                StagingRecord.id.in_(ids),
                StagingRecord.validation_state == ValidationState.RECONCILED,
            )
            .values(validation_state=ValidationState.PUBLISHED, published_version=version)
            .execution_options(synchronize_session=False)
        )


async def latest_in_scope(
    session: AsyncSession, source_id: uuid.UUID, scope: str, after: str | None, limit: int
) -> Sequence[Row[StagingRecord, str]]:
    """A keyset page (by external id) of the latest staged record of each external id
    observed by a run of ``scope``, with that run's status."""
    query = (
        select(StagingRecord, IngestionRun.status)
        .join(IngestionRun, IngestionRun.id == StagingRecord.run_id)
        .ext(distinct_on(StagingRecord.external_id))
        .where(
            StagingRecord.source_id == source_id,
            StagingRecord.record_type == RecordType.MATCH,
            IngestionRun.scope == scope,
        )
        .order_by(StagingRecord.external_id, StagingRecord.staged_seq.desc())
        .limit(limit)
    )
    if after is not None:
        query = query.where(StagingRecord.external_id > after)
    return (await session.execute(query)).all()


async def held_external_ids(
    session: AsyncSession,
    source_id: uuid.UUID,
    record_ids: Sequence[uuid.UUID],
    external_ids: Sequence[str],
) -> set[str]:
    """External ids with an open duplicate issue: on the record itself, or unlinked (the
    first occurrence was unchanged) in a run of the source."""
    rows = await session.scalars(
        select(IngestionIssue.record_ref)
        .join(IngestionRun, IngestionRun.id == IngestionIssue.run_id)
        .where(
            IngestionRun.source_id == source_id,
            IngestionIssue.code == IssueCode.CONFLICTING_DUPLICATE,
            IngestionIssue.resolution == IssueResolution.OPEN,
            IngestionIssue.severity == IssueSeverity.ERROR,
            or_(
                IngestionIssue.staging_record_id.in_(set(record_ids)),
                and_(
                    IngestionIssue.staging_record_id.is_(None),
                    IngestionIssue.record_ref.in_(set(external_ids)),
                ),
            ),
        )
    )
    return set(rows)


async def verdicts(
    session: AsyncSession, record_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, StagingReconciliation]:
    rows = await session.scalars(
        select(StagingReconciliation).where(
            StagingReconciliation.staging_record_id.in_(set(record_ids))
        )
    )
    return {row.staging_record_id: row for row in rows}


async def record_issues(
    session: AsyncSession, record_ids: Sequence[uuid.UUID], codes: Iterable[str]
) -> Sequence[IngestionIssue]:
    """The open or ignored issues with ``codes`` of the records (resolved ones are done)."""
    result = await session.scalars(
        select(IngestionIssue)
        .where(
            IngestionIssue.staging_record_id.in_(set(record_ids)),
            IngestionIssue.code.in_(set(codes)),
            IngestionIssue.resolution != IssueResolution.RESOLVED,
        )
        .order_by(IngestionIssue.created_at, IngestionIssue.id)
        .with_for_update()
    )
    return result.all()


async def superseded_issues(
    session: AsyncSession,
    source_id: uuid.UUID,
    external_ids: Sequence[str],
    latest_ids: Sequence[uuid.UUID],
    codes: Iterable[str],
) -> Sequence[IngestionIssue]:
    """Open issues with ``codes`` on older records of the external ids."""
    result = await session.scalars(
        select(IngestionIssue)
        .join(StagingRecord, StagingRecord.id == IngestionIssue.staging_record_id)
        .where(
            StagingRecord.source_id == source_id,
            StagingRecord.record_type == RecordType.MATCH,
            StagingRecord.external_id.in_(set(external_ids)),
            StagingRecord.id.not_in(set(latest_ids)),
            IngestionIssue.code.in_(set(codes)),
            IngestionIssue.resolution == IssueResolution.OPEN,
        )
        .with_for_update(of=IngestionIssue)
    )
    return result.all()


async def lock_issue(session: AsyncSession, issue_id: uuid.UUID) -> IngestionIssue | None:
    return await session.scalar(
        select(IngestionIssue)
        .where(IngestionIssue.id == issue_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
