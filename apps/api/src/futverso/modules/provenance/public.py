"""Read facade of provenance for other modules (architecture §3).

The matches service calls ``lock_publishable_records`` inside ``publish_release``: the
licence gate of every published change (ADR-018).
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.provenance import repository
from futverso.modules.provenance.errors import SourceUsageNotPermittedError
from futverso.modules.provenance.models import LicenceStatus

__all__ = ["PublishableRecord", "SourceUsageNotPermittedError", "lock_publishable_records"]


@dataclass(frozen=True, slots=True)
class PublishableRecord:
    id: uuid.UUID
    source_id: uuid.UUID
    publishable: bool  # the source is approved for storage and display


async def lock_publishable_records(
    session: AsyncSession, record_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, PublishableRecord]:
    """The known records among ``record_ids``; their sources stay share-locked until the
    caller's transaction ends, so a licence review cannot change them in between."""
    rows = await repository.lock_record_sources(session, record_ids)
    return {
        record_id: PublishableRecord(
            id=record_id,
            source_id=source_id,
            publishable=status == LicenceStatus.APPROVED and storage and display,
        )
        for record_id, source_id, status, storage, display in rows
    }
