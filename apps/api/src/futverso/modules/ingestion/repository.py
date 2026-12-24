"""Ingestion persistence. Flushes, never commits: the service owns the transactions."""

import uuid
from collections.abc import Sequence

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.ingestion.models import (
    IngestionRun,
    RecordType,
    RunStatus,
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
