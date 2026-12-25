"""Read facade of provenance for other modules (architecture §3).

The matches service calls ``lock_publishable_records`` inside ``publish_release``: the
licence gate of every published change (ADR-018).
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import (
    ColumnElement,
    ColumnExpressionArgument,
    Subquery,
    Uuid,
    column,
    exists,
    func,
    literal,
    or_,
    select,
    values,
)
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.provenance import repository
from futverso.modules.provenance.errors import SourceUsageNotPermittedError
from futverso.modules.provenance.models import (
    ExternalMapping,
    LicenceStatus,
    MappingEntity,
    MappingStatus,
    Source,
    SourceRecord,
    SourceTakedown,
    TakedownAction,
)
from futverso.modules.provenance.rules import payload_checksum

__all__ = [
    "ConfirmedMapping",
    "DisplayableRecord",
    "LicenceStatus",
    "MappingEntity",
    "MappingStatus",
    "MappingView",
    "PublishableRecord",
    "SourceSummary",
    "SourceUsageNotPermittedError",
    "active_mappings",
    "active_withholds",
    "confirmed_mappings",
    "displayable_match_records",
    "lock_publishable_records",
    "lock_source_share",
    "payload_checksum",
    "record_sources",
    "records_acquired_at",
    "source_by_id",
    "source_by_slug",
    "withheld_clause",
    "withheld_records",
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
    allows_display: bool = False
    attribution: str | None = None  # the credit shown next to its data (ADR-018)

    @property
    def publishable(self) -> bool:
        """Approved for storage and display: what ``publish_release`` requires."""
        return self.licence_status == LicenceStatus.APPROVED and (
            self.allows_storage and self.allows_display
        )


def _summary(source: Source | None) -> SourceSummary | None:
    if source is None:
        return None
    return SourceSummary(
        id=source.id,
        slug=source.slug,
        is_synthetic=source.is_synthetic,
        licence_status=LicenceStatus(source.licence_status),
        allows_storage=source.allows_storage,
        allows_display=source.allows_display,
        attribution=source.attribution,
    )


async def source_by_slug(session: AsyncSession, slug: str) -> SourceSummary | None:
    return _summary(await session.scalar(select(Source).where(Source.slug == slug)))


async def source_by_id(session: AsyncSession, source_id: uuid.UUID) -> SourceSummary | None:
    return _summary(await session.scalar(select(Source).where(Source.id == source_id)))


@dataclass(frozen=True, slots=True)
class MappingView:
    canonical_id: uuid.UUID
    status: MappingStatus  # proposed or confirmed: only confirmed ones resolve
    mapping_id: uuid.UUID | None = None


async def active_mappings(
    session: AsyncSession,
    source_id: uuid.UUID,
    entity_type: MappingEntity,
    external_ids: Sequence[str],
) -> dict[str, MappingView]:
    """``external id -> mapping`` for the proposed or confirmed mappings of ``external_ids``
    (at most one per key: a partial unique index). Rejected and retired ones are absent."""
    if not external_ids:
        return {}
    rows = await session.execute(
        select(
            ExternalMapping.external_id,
            ExternalMapping.canonical_id,
            ExternalMapping.status,
            ExternalMapping.id,
        ).where(
            ExternalMapping.source_id == source_id,
            ExternalMapping.entity_type == entity_type,
            ExternalMapping.external_id.in_(set(external_ids)),
            ExternalMapping.status.in_((MappingStatus.PROPOSED, MappingStatus.CONFIRMED)),
        )
    )
    return {
        key: MappingView(canonical_id=canonical_id, status=MappingStatus(status), mapping_id=id_)
        for key, canonical_id, status, id_ in rows
    }


async def records_acquired_at(
    session: AsyncSession, record_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, datetime]:
    """``record id -> acquired_at`` of the known records among ``record_ids``."""
    if not record_ids:
        return {}
    rows = await session.execute(
        select(SourceRecord.id, SourceRecord.acquired_at).where(
            SourceRecord.id.in_(set(record_ids))
        )
    )
    return {record_id: acquired_at for record_id, acquired_at in rows}


MATCH_RECORD_TYPE = "match"


@dataclass(frozen=True, slots=True)
class DisplayableRecord:
    """The public face of a per-match source record (ADR-025): no payload, no checksum."""

    source: str  # the source's slug
    external_id: str
    reference_uri: str | None
    attribution: str | None


async def displayable_match_records(
    session: AsyncSession, record_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, DisplayableRecord]:
    """The per-match records among ``record_ids`` whose source is approved for display.

    Records of another type (for example a seed release record), of a pending or rejected
    source, or of a source with display turned off are absent. One query.
    """
    if not record_ids:
        return {}
    rows = await session.execute(
        select(
            SourceRecord.id,
            Source.slug,
            SourceRecord.external_id,
            SourceRecord.reference_uri,
            Source.attribution,
        )
        .join(Source, Source.id == SourceRecord.source_id)
        .where(
            SourceRecord.id.in_(set(record_ids)),
            SourceRecord.record_type == MATCH_RECORD_TYPE,
            Source.licence_status == LicenceStatus.APPROVED,
            Source.allows_display.is_(True),
        )
    )
    return {
        record_id: DisplayableRecord(slug, external_id, reference_uri, attribution)
        for record_id, slug, external_id, reference_uri, attribution in rows
    }


# Coverage (task 03.5a, ADR-026).


async def record_sources(
    session: AsyncSession, record_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, SourceSummary]:
    """``record id -> its source`` for the known records among ``record_ids``. One query."""
    if not record_ids:
        return {}
    rows = await session.execute(
        select(SourceRecord.id, Source)
        .join(Source, Source.id == SourceRecord.source_id)
        .where(SourceRecord.id.in_(set(record_ids)))
    )
    found: dict[uuid.UUID, SourceSummary] = {}
    for record_id, source in rows:
        summary = _summary(source)
        if summary is not None:  # pragma: no branch - an inner join
            found[record_id] = summary
    return found


@dataclass(frozen=True, slots=True)
class ConfirmedMapping:
    source_id: uuid.UUID
    external_id: str
    canonical_id: uuid.UUID


async def confirmed_mappings(
    session: AsyncSession,
    entity_type: MappingEntity,
    *,
    canonical_id: uuid.UUID | None = None,
    source_id: uuid.UUID | None = None,
) -> list[ConfirmedMapping]:
    """The confirmed mappings of ``entity_type`` to ``canonical_id`` and/or from
    ``source_id``, by (source id, external id). One query."""
    query = select(
        ExternalMapping.source_id, ExternalMapping.external_id, ExternalMapping.canonical_id
    ).where(
        ExternalMapping.entity_type == entity_type,
        ExternalMapping.status == MappingStatus.CONFIRMED,
    )
    if canonical_id is not None:
        query = query.where(ExternalMapping.canonical_id == canonical_id)
    if source_id is not None:
        query = query.where(ExternalMapping.source_id == source_id)
    rows = await session.execute(
        query.order_by(ExternalMapping.source_id, ExternalMapping.external_id)
    )
    return [ConfirmedMapping(source, external, canonical) for source, external, canonical in rows]


async def lock_source_share(session: AsyncSession, source_id: uuid.UUID) -> bool:
    """Share-locks the source until the caller's transaction ends; False when unknown."""
    return await repository.lock_source(session, source_id, share=True) is not None


# Takedowns (task 03.8a, ADR-030).


def _latest_takedowns(at: ColumnElement[datetime]) -> Subquery:
    """The latest row in effect at ``at`` of each (source, season) takedown scope."""
    return (
        select(SourceTakedown.source_id, SourceTakedown.season_id, SourceTakedown.action,
               SourceTakedown.effective_at)
        .ext(distinct_on(SourceTakedown.source_id, SourceTakedown.season_id))
        .where(SourceTakedown.effective_at <= at)
        .order_by(SourceTakedown.source_id, SourceTakedown.season_id)
        .order_by(SourceTakedown.effective_at.desc(), SourceTakedown.seq.desc())
        .subquery("latest_takedown")
    )  # fmt: skip


async def active_withholds(
    session: AsyncSession, source_id: uuid.UUID
) -> list[tuple[uuid.UUID | None, datetime]]:
    """``(season id or None for the whole source, effective at)`` of the source's withholds
    in effect now, the whole source first, then by season id."""
    latest = _latest_takedowns(func.now())
    rows = await session.execute(
        select(latest.c.season_id, latest.c.effective_at)
        .where(latest.c.source_id == source_id, latest.c.action == TakedownAction.WITHHOLD)
        .order_by(latest.c.season_id.asc().nulls_first())
    )
    return [(season_id, effective_at) for season_id, effective_at in rows]


def withheld_clause(
    record_id: ColumnExpressionArgument[uuid.UUID | None],
    season_id: ColumnExpressionArgument[uuid.UUID],
    *,
    now: datetime | None = None,
) -> ColumnElement[bool]:
    """True when the record's source withholds the season's results at ``now`` (the
    transaction time by default): the latest row in effect of the whole source, or of the
    season, is a ``withhold``. Correlates with the caller's query through ``record_id``
    and ``season_id``."""
    latest = _latest_takedowns(func.now() if now is None else literal(now))
    return exists().where(
        SourceRecord.id == record_id,
        latest.c.source_id == SourceRecord.source_id,
        latest.c.action == TakedownAction.WITHHOLD,
        or_(latest.c.season_id.is_(None), latest.c.season_id == season_id),
    )


async def withheld_records(
    session: AsyncSession,
    keys: Sequence[tuple[uuid.UUID, uuid.UUID]],
    *,
    now: datetime | None = None,
) -> set[tuple[uuid.UUID, uuid.UUID]]:
    """The ``(record id, season id)`` pairs among ``keys`` whose results are withheld."""
    if not keys:
        return set()
    bound = values(
        column("record_id", Uuid()), column("season_id", Uuid()), name="withheld_key"
    ).data(sorted(set(keys), key=str))
    rows = await session.execute(
        select(bound.c.record_id, bound.c.season_id).where(
            withheld_clause(bound.c.record_id, bound.c.season_id, now=now)
        )
    )
    return {(record_id, season_id) for record_id, season_id in rows}
