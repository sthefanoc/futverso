"""Read facade of provenance for other modules (architecture §3).

The matches service calls ``lock_publishable_records`` inside ``publish_release``: the
licence gate of every published change (ADR-018).
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.provenance import repository
from futverso.modules.provenance.errors import SourceUsageNotPermittedError
from futverso.modules.provenance.models import LicenceStatus, Source
from futverso.modules.provenance.rules import payload_checksum

__all__ = [
    "LicenceStatus",
    "PublishableRecord",
    "SourceSummary",
    "SourceUsageNotPermittedError",
    "lock_publishable_records",
    "payload_checksum",
    "source_by_id",
    "source_by_slug",
]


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


@dataclass(frozen=True, slots=True)
class SourceSummary:
    id: uuid.UUID
    slug: str
    is_synthetic: bool
    licence_status: LicenceStatus
    allows_storage: bool


def _summary(source: Source | None) -> SourceSummary | None:
    if source is None:
        return None
    return SourceSummary(
        id=source.id,
        slug=source.slug,
        is_synthetic=source.is_synthetic,
        licence_status=LicenceStatus(source.licence_status),
        allows_storage=source.allows_storage,
    )


async def source_by_slug(session: AsyncSession, slug: str) -> SourceSummary | None:
    return _summary(await session.scalar(select(Source).where(Source.slug == slug)))


async def source_by_id(session: AsyncSession, source_id: uuid.UUID) -> SourceSummary | None:
    return _summary(await session.scalar(select(Source).where(Source.id == source_id)))
