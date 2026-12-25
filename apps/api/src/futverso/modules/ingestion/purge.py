"""Purge of staged payloads (ADR-030): what a licence rejection or a retention limit needs.

The normalised payloads staged before a time become NULL; every record keeps its
identity, checksum and state, and its ``normalized_payload_purged_at`` says when. A
purged record is skipped by reconciliation and approval, and a re-sync of the same data
stages it again. Allowed whatever the licence status, like the raw purge (ADR-018).
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import null, update
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.ingestion.errors import IngestionValidationError, UnknownReferenceError
from futverso.modules.ingestion.models import StagingRecord
from futverso.modules.ingestion.service import transaction
from futverso.modules.provenance import public as provenance


async def purge_staged_payloads(
    session: AsyncSession,
    *,
    source_id: uuid.UUID,
    staged_before: datetime,
    now: datetime | None = None,
) -> int:
    """Drops the payloads of the source's records staged before ``staged_before``.

    Returns how many records were purged (already purged ones are not counted). The
    source is share-locked, as for a raw purge. One statement, one commit.
    """
    purged_at = now or datetime.now(UTC)
    if staged_before.utcoffset() is None or purged_at.utcoffset() is None:
        raise IngestionValidationError("Datetimes must include a time zone.")

    async def work() -> int:
        if not await provenance.lock_source_share(session, source_id):
            raise UnknownReferenceError("The source does not exist.")
        purged = await session.scalars(
            update(StagingRecord)
            .where(
                StagingRecord.source_id == source_id,
                StagingRecord.created_at < staged_before,
                StagingRecord.normalized_payload.is_not(None),
            )
            .values(normalized_payload=null(), normalized_payload_purged_at=purged_at)
            .returning(StagingRecord.id)
            .execution_options(synchronize_session=False)
        )
        return len(purged.all())

    return await transaction(session, work)
