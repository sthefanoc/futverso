"""Provenance persistence. Flushes, never commits: the service owns the transaction."""

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import Row, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.provenance.models import (
    ExternalMapping,
    MappingStatus,
    Source,
    SourceRecord,
    SourceTakedown,
)


async def lock_source(session: AsyncSession, source_id: uuid.UUID, *, share: bool) -> Source | None:
    """The source, locked ``FOR SHARE`` (writers of records) or ``FOR UPDATE`` (reviews).

    A licence review therefore waits for in-flight observations and publications that use
    the source, and they wait for it (ADR-018).
    """
    return await session.scalar(
        select(Source)
        .where(Source.id == source_id)
        .with_for_update(read=share)
        .execution_options(populate_existing=True)
    )


async def lock_record_sources(
    session: AsyncSession, record_ids: Sequence[uuid.UUID]
) -> Sequence[Row[uuid.UUID, uuid.UUID, str, bool, bool]]:
    """``(record id, source id, licence status, storage, display)``, sources ``FOR SHARE``.

    Rows are locked in source id order, after the caller's own locks (publication lock,
    then matches by id), so concurrent publishers and reviewers never deadlock.
    """
    if not record_ids:
        return []
    result = await session.execute(
        select(
            SourceRecord.id,
            Source.id,
            Source.licence_status,
            Source.allows_storage,
            Source.allows_display,
        )
        .join(Source, Source.id == SourceRecord.source_id)
        .where(SourceRecord.id.in_(set(record_ids)))
        .order_by(Source.id, SourceRecord.id)
        .with_for_update(read=True, of=Source)
    )
    return result.all()


async def insert_record(session: AsyncSession, values: dict[str, Any]) -> uuid.UUID | None:
    """Inserts the record; ``None`` when the same observation already exists."""
    return await session.scalar(
        insert(SourceRecord)
        .values(**values)
        .on_conflict_do_nothing(
            index_elements=["source_id", "record_type", "external_id", "checksum"]
        )
        .returning(SourceRecord.id)
    )


async def record_source_id(session: AsyncSession, record_id: uuid.UUID) -> uuid.UUID | None:
    return await session.scalar(select(SourceRecord.source_id).where(SourceRecord.id == record_id))


async def find_record(
    session: AsyncSession, source_id: uuid.UUID, record_type: str, external_id: str, checksum: str
) -> SourceRecord | None:
    return await session.scalar(
        select(SourceRecord).where(
            SourceRecord.source_id == source_id,
            SourceRecord.record_type == record_type,
            SourceRecord.external_id == external_id,
            SourceRecord.checksum == checksum,
        )
    )


async def find_records(
    session: AsyncSession, source_id: uuid.UUID, keys: Sequence[tuple[str, str, str]]
) -> dict[tuple[str, str, str], SourceRecord]:
    """Records by ``(record type, external id, checksum)`` within one source."""
    if not keys:
        return {}
    result = await session.scalars(
        select(SourceRecord).where(
            SourceRecord.source_id == source_id,
            tuple_(SourceRecord.record_type, SourceRecord.external_id, SourceRecord.checksum).in_(
                keys
            ),
        )
    )
    return {(r.record_type, r.external_id, r.checksum): r for r in result}


async def purge_payloads(
    session: AsyncSession, source_id: uuid.UUID, acquired_before: datetime, now: datetime
) -> int:
    purged = await session.scalars(
        update(SourceRecord)
        .where(
            SourceRecord.source_id == source_id,
            SourceRecord.acquired_at < acquired_before,
            SourceRecord.payload.is_not(None),
        )
        .values(payload=None, payload_purged_at=now)
        .returning(SourceRecord.id)
        .execution_options(synchronize_session=False)
    )
    return len(purged.all())


async def lock_mapping(session: AsyncSession, mapping_id: uuid.UUID) -> ExternalMapping | None:
    return await session.scalar(
        select(ExternalMapping)
        .where(ExternalMapping.id == mapping_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def confirmed_canonical_id(
    session: AsyncSession, source_id: uuid.UUID, entity_type: str, external_id: str
) -> uuid.UUID | None:
    return await session.scalar(
        select(ExternalMapping.canonical_id).where(
            ExternalMapping.source_id == source_id,
            ExternalMapping.entity_type == entity_type,
            ExternalMapping.external_id == external_id,
            ExternalMapping.status == MappingStatus.CONFIRMED,
        )
    )


async def lock_active_mappings(
    session: AsyncSession, source_id: uuid.UUID, entity_type: str, external_ids: Sequence[str]
) -> dict[str, ExternalMapping]:
    """The proposed or confirmed mappings of ``external_ids``, locked for update."""
    if not external_ids:
        return {}
    rows = await session.scalars(
        select(ExternalMapping)
        .where(
            ExternalMapping.source_id == source_id,
            ExternalMapping.entity_type == entity_type,
            ExternalMapping.external_id.in_(set(external_ids)),
            ExternalMapping.status.in_((MappingStatus.PROPOSED, MappingStatus.CONFIRMED)),
        )
        .order_by(ExternalMapping.external_id)
        .with_for_update()
    )
    return {mapping.external_id: mapping for mapping in rows}


async def list_display_sources(
    session: AsyncSession, *, after: tuple[str, uuid.UUID] | None, fetch: int
) -> Sequence[Source]:
    """Sources approved for display, ordered by ``(slug, id)`` ascending (task 03.5b)."""
    query = select(Source).where(Source.allows_display.is_(True))
    if after is not None:
        query = query.where(tuple_(Source.slug, Source.id) > tuple_(*after))
    result = await session.scalars(query.order_by(Source.slug, Source.id).limit(fetch))
    return result.all()


async def latest_takedown(
    session: AsyncSession, source_id: uuid.UUID, season_id: uuid.UUID | None
) -> SourceTakedown | None:
    """The latest takedown row of exactly this scope (``season_id`` None: the source)."""
    season = (
        SourceTakedown.season_id.is_(None)
        if season_id is None
        else SourceTakedown.season_id == season_id
    )
    return await session.scalar(
        select(SourceTakedown)
        .where(SourceTakedown.source_id == source_id, season)
        .order_by(SourceTakedown.effective_at.desc(), SourceTakedown.seq.desc())
        .limit(1)
    )
