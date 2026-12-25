"""Provenance write service: sources and their licence review, observations, mappings.

Not exposed over HTTP; ingestion (Stage 03) and the admin CLI (02.5) call it. Every
function commits (or rolls back) its own transaction.
"""

import re
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, fields
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.core import events
from futverso.core.errors import AppError
from futverso.modules.catalog import public as catalog
from futverso.modules.matches import public as matches
from futverso.modules.provenance import repository
from futverso.modules.provenance.errors import (
    CONSTRAINT_ERRORS,
    InvalidMappingTransitionError,
    MappingConflictError,
    ProvenanceValidationError,
    SourceUsageNotPermittedError,
    TakedownNotActiveError,
    TakedownSeasonUnknownError,
    UnknownReferenceError,
)
from futverso.modules.provenance.models import (
    ExternalMapping,
    LicenceStatus,
    MappingEntity,
    MappingStatus,
    Source,
    SourceKind,
    SourceRecord,
    SourceTakedown,
    TakedownAction,
)
from futverso.modules.provenance.rules import is_checksum, is_fictional_url, payload_checksum

# What the CHECK on source_takedown.reason refuses as [[:cntrl:]].
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_INVALID = "The provenance data does not satisfy the provenance rules."
_UNKNOWN_SOURCE = "The source does not exist."
_MAX_CLOCK_SKEW = timedelta(minutes=5)
# Allowed mapping transitions; the database trigger enforces the same graph.
_TRANSITIONS = {
    (MappingStatus.PROPOSED, MappingStatus.CONFIRMED),
    (MappingStatus.PROPOSED, MappingStatus.REJECTED),
    (MappingStatus.CONFIRMED, MappingStatus.RETIRED),
}


@dataclass(frozen=True, slots=True)
class SourceUses:
    """What the licence allows. Every use is off unless a review approves it."""

    storage: bool = False
    display: bool = False
    redistribution: bool = False
    derived: bool = False
    ml: bool = False
    fantasy: bool = False

    def columns(self) -> dict[str, bool]:
        return {f"allows_{item.name}": getattr(self, item.name) for item in fields(self)}


def _domain_error(exc: IntegrityError) -> AppError | None:
    constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
    if constraint in CONSTRAINT_ERRORS:
        known = CONSTRAINT_ERRORS[constraint]
        return type(known)(known.detail)
    if isinstance(constraint, str) and constraint.startswith("ck_"):
        return ProvenanceValidationError(_INVALID)
    return None


async def _transaction[T](session: AsyncSession, work: Callable[[], Awaitable[T]]) -> T:
    """Runs ``work`` and commits; maps database errors to fixed-text domain errors."""
    try:
        result = await work()
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        error = _domain_error(exc)
        if error is None:
            raise
        raise error from None
    except DataError:
        await session.rollback()
        raise ProvenanceValidationError(_INVALID) from None
    except BaseException:
        await session.rollback()
        raise
    return result


def _now(now: datetime | None) -> datetime:
    value = now or datetime.now(UTC)
    if value.utcoffset() is None:
        raise ProvenanceValidationError("Datetimes must include a time zone.")
    return value


async def _source(session: AsyncSession, source_id: uuid.UUID, *, share: bool) -> Source:
    source = await repository.lock_source(session, source_id, share=share)
    if source is None:
        raise UnknownReferenceError(_UNKNOWN_SOURCE)
    return source


async def register_source(
    session: AsyncSession,
    *,
    slug: str,
    name: str,
    kind: SourceKind,
    homepage_url: str | None = None,
    terms_url: str | None = None,
    attribution: str | None = None,
    raw_retention_days: int | None = None,
    is_synthetic: bool = False,
    synthetic_uses: SourceUses | None = None,
) -> Source:
    """A new source, ``pending`` with every use off.

    A synthetic source (fictional data, ``.example`` URLs only) may be approved at once
    with ``synthetic_uses``: there is no third-party licence to review.
    """
    if synthetic_uses is not None and not is_synthetic:
        raise ProvenanceValidationError("Only a synthetic source is approved on registration.")
    if is_synthetic and not (is_fictional_url(homepage_url) and is_fictional_url(terms_url)):
        raise ProvenanceValidationError("A synthetic source may only use .example URLs.")
    source = Source(
        slug=slug,
        name=name,
        kind=kind,
        homepage_url=homepage_url,
        terms_url=terms_url,
        attribution=attribution,
        raw_retention_days=raw_retention_days,
        is_synthetic=is_synthetic,
        licence_status=LicenceStatus.PENDING if synthetic_uses is None else LicenceStatus.APPROVED,
        **(synthetic_uses or SourceUses()).columns(),
    )

    async def work() -> Source:
        session.add(source)
        await session.flush()
        return source

    return await _transaction(session, work)


async def review_source_terms(
    session: AsyncSession,
    *,
    source_id: uuid.UUID,
    status: LicenceStatus,
    reviewed_by: str,
    reviewed_on: date,
    uses: SourceUses | None = None,
    terms_url: str | None = None,
    attribution: str | None = None,
    raw_retention_days: int | None = None,
    note: str | None = None,
) -> Source:
    """Records a licence review. The source is locked ``FOR UPDATE``: the review waits for
    observations and publications in flight and blocks new ones until it commits.

    Rejecting a source turns every use off. Its published revisions stay (ADR-018).
    """
    granted = uses or SourceUses()
    if status != LicenceStatus.APPROVED and any(granted.columns().values()):
        raise ProvenanceValidationError("Only an approved source may allow uses.")

    async def work() -> Source:
        source = await _source(session, source_id, share=False)
        url = terms_url or source.terms_url
        if source.is_synthetic and not is_fictional_url(url):
            raise ProvenanceValidationError("A synthetic source may only use .example URLs.")
        source.licence_status = status
        for column, allowed in granted.columns().items():
            setattr(source, column, allowed)
        source.terms_url = url
        source.terms_reviewed_on = reviewed_on
        source.terms_reviewed_by = reviewed_by
        source.attribution = attribution if attribution is not None else source.attribution
        if raw_retention_days is not None:
            source.raw_retention_days = raw_retention_days
        source.licence_note = note
        await session.flush()
        return source

    return await _transaction(session, work)


async def record_observation(
    session: AsyncSession,
    *,
    source_id: uuid.UUID,
    record_type: str,
    external_id: str,
    acquired_at: datetime,
    payload: dict[str, Any] | None = None,
    checksum: str | None = None,
    reference_uri: str | None = None,
    now: datetime | None = None,
) -> SourceRecord:
    """Records one observation; idempotent on (source, type, external id, checksum).

    The checksum is the SHA-256 of the payload's canonical JSON. A payload is stored only
    when the source is approved for storage; otherwise only a checksum is accepted. A
    rejected source accepts nothing.
    """
    if payload is not None:
        computed = payload_checksum(payload)
        if checksum is not None and checksum != computed:
            raise ProvenanceValidationError("The checksum does not match the payload.")
        checksum = computed
    if checksum is None or not is_checksum(checksum):
        raise ProvenanceValidationError("A record needs a payload or a SHA-256 checksum.")
    if acquired_at.utcoffset() is None or acquired_at > _now(now) + _MAX_CLOCK_SKEW:
        raise ProvenanceValidationError("The acquisition time is invalid.")
    key = (source_id, record_type, external_id, checksum)

    async def work() -> SourceRecord:
        source = await _source(session, source_id, share=True)
        if source.licence_status == LicenceStatus.REJECTED:
            raise SourceUsageNotPermittedError("The source's licence was rejected.")
        if payload is not None and not (
            source.licence_status == LicenceStatus.APPROVED and source.allows_storage
        ):
            raise SourceUsageNotPermittedError("The source's licence does not allow storage.")
        await repository.insert_record(
            session,
            {
                "source_id": source_id,
                "record_type": record_type,
                "external_id": external_id,
                "checksum": checksum,
                "acquired_at": acquired_at,
                "reference_uri": reference_uri,
                "payload": payload,
            },
        )
        record = await repository.find_record(session, *key)
        if record is None:  # pragma: no cover - inserted now, or by an identical observation
            raise RuntimeError("the observation vanished inside its transaction")
        return record

    return await _transaction(session, work)


@dataclass(frozen=True, slots=True)
class Observation:
    record_type: str
    external_id: str
    payload: dict[str, Any]
    reference_uri: str | None = None


async def record_observations(
    session: AsyncSession,
    *,
    source_id: uuid.UUID,
    acquired_at: datetime,
    observations: Sequence[Observation],
    now: datetime | None = None,
) -> list[SourceRecord]:
    """``record_observation`` for a batch, in one transaction; results in input order.

    Same rules: the source is share-locked once; a rejected source, or one not approved
    for storage, accepts nothing; identical observations are stored once.
    """
    if acquired_at.utcoffset() is None or acquired_at > _now(now) + _MAX_CLOCK_SKEW:
        raise ProvenanceValidationError("The acquisition time is invalid.")
    keys = [
        (item.record_type, item.external_id, payload_checksum(item.payload))
        for item in observations
    ]

    async def work() -> list[SourceRecord]:
        source = await _source(session, source_id, share=True)
        if not (source.licence_status == LicenceStatus.APPROVED and source.allows_storage):
            raise SourceUsageNotPermittedError("The source's licence does not allow storage.")
        unique = dict(zip(keys, observations, strict=True))
        for (record_type, external_id, checksum), item in unique.items():
            await repository.insert_record(
                session,
                {
                    "source_id": source_id,
                    "record_type": record_type,
                    "external_id": external_id,
                    "checksum": checksum,
                    "acquired_at": acquired_at,
                    "reference_uri": item.reference_uri,
                    "payload": item.payload,
                },
            )
        found = await repository.find_records(session, source_id, list(unique))
        return [found[key] for key in keys]

    return await _transaction(session, work)


async def purge_payloads(
    session: AsyncSession,
    *,
    source_id: uuid.UUID,
    acquired_before: datetime,
    now: datetime | None = None,
) -> int:
    """Drops the raw payloads acquired before ``acquired_before``; checksums stay.

    Allowed whatever the licence status (purging is how a rejection is honoured).
    """
    purged_at = _now(now)
    if acquired_before.utcoffset() is None:
        raise ProvenanceValidationError("Datetimes must include a time zone.")

    async def work() -> int:
        await _source(session, source_id, share=True)
        return await repository.purge_payloads(session, source_id, acquired_before, purged_at)

    return await _transaction(session, work)


async def record_takedown(
    session: AsyncSession,
    *,
    source_id: uuid.UUID,
    action: TakedownAction,
    reason: str,
    actor: str,
    season_id: uuid.UUID | None = None,
    effective_at: datetime | None = None,
    now: datetime | None = None,
) -> SourceTakedown:
    """Appends a ``withhold`` or ``reinstate`` row for the source or one of its seasons
    (ADR-030) and announces it (``data.changed``). No revision is ever deleted: reads hide
    the results of withheld matches.

    The source is locked ``FOR UPDATE``, as a review is: a publication in flight finishes
    first. A reinstate needs a withhold of the same scope as its latest row, and no row
    may take effect before the scope's latest one.
    """
    effective = effective_at or _now(now)
    if effective.utcoffset() is None:
        raise ProvenanceValidationError("Datetimes must include a time zone.")
    if not reason.strip() or len(reason) > 500 or _CONTROL.search(reason):
        raise ProvenanceValidationError(
            "A takedown reason is 1 to 500 characters, without control characters."
        )

    async def work() -> SourceTakedown:
        await _source(session, source_id, share=False)
        if season_id is not None and not await catalog.existing_ids(
            session, MappingEntity.SEASON, [season_id]
        ):
            raise TakedownSeasonUnknownError("The season does not exist.")
        latest = await repository.latest_takedown(session, source_id, season_id)
        if action == TakedownAction.REINSTATE and (
            latest is None or latest.action != TakedownAction.WITHHOLD
        ):
            raise TakedownNotActiveError("There is no takedown of this scope to lift.")
        if latest is not None and effective < latest.effective_at:
            # It would sort before the latest row and never take effect.
            raise ProvenanceValidationError(
                "effective_at must not precede the scope's latest takedown row."
            )
        row = SourceTakedown(
            source_id=source_id, season_id=season_id, action=action, reason=reason,
            actor=actor, effective_at=effective,
        )  # fmt: skip
        session.add(row)
        await session.flush()
        await events.enqueue(
            session, event_type=events.DATA_CHANGED, aggregate_type="source",
            aggregate_id=str(source_id),
            payload={"reason": "takedown", "action": action.value,
                     "season_id": None if season_id is None else str(season_id)},
        )  # fmt: skip
        return row

    return await _transaction(session, work)


async def _canonical_exists(
    session: AsyncSession, entity_type: MappingEntity, canonical_id: uuid.UUID
) -> bool:
    if entity_type == MappingEntity.MATCH:
        return canonical_id in await matches.existing_match_ids(session, [canonical_id])
    return canonical_id in await catalog.existing_ids(session, entity_type, [canonical_id])


async def propose_mapping(
    session: AsyncSession,
    *,
    source_id: uuid.UUID,
    entity_type: MappingEntity,
    external_id: str,
    canonical_id: uuid.UUID,
    proposed_by: str,
    source_record_id: uuid.UUID | None = None,
    note: str | None = None,
) -> ExternalMapping:
    """Proposes ``(source, entity type, external id) -> canonical id`` for review.

    Raises MappingConflictError when the key already has a proposed or confirmed mapping.
    """

    async def work() -> ExternalMapping:
        source = await _source(session, source_id, share=True)
        if source.licence_status == LicenceStatus.REJECTED:
            raise SourceUsageNotPermittedError("The source's licence was rejected.")
        if not await _canonical_exists(session, entity_type, canonical_id):
            raise UnknownReferenceError("The canonical entity does not exist.")
        if source_record_id is not None and (
            await repository.record_source_id(session, source_record_id) != source_id
        ):
            raise UnknownReferenceError("The source record does not exist for this source.")
        mapping = ExternalMapping(
            source_id=source_id,
            entity_type=entity_type,
            external_id=external_id,
            canonical_id=canonical_id,
            proposed_by=proposed_by,
            source_record_id=source_record_id,
            note=note,
        )
        session.add(mapping)
        await session.flush()
        return mapping

    return await _transaction(session, work)


@dataclass(frozen=True, slots=True)
class IngestedMatchMapping:
    """A match that ingestion created from ``external_id`` (ADR-024)."""

    external_id: str
    match_id: uuid.UUID
    source_record_id: uuid.UUID


async def confirm_ingested_match_mappings(
    session: AsyncSession,
    *,
    source_id: uuid.UUID,
    items: Sequence[IngestedMatchMapping],
    actor: str,
    note: str,
    now: datetime | None = None,
) -> int:
    """Confirms ``external id -> match`` for matches an ingestion approval created, with
    ``actor`` as proposer and reviewer (owner decision, Stage 03): identity creation, not
    a match by name. Only ``match`` mappings; one transaction. Returns how many mappings
    were created or confirmed; a confirmed mapping to the same match is left as it is.

    Raises MappingConflictError when a key is mapped to another match.
    """
    reviewed_at = _now(now)

    async def work() -> int:
        source = await _source(session, source_id, share=True)
        if source.licence_status == LicenceStatus.REJECTED:
            raise SourceUsageNotPermittedError("The source's licence was rejected.")
        wanted = {item.external_id: item for item in items}
        known = await matches.existing_match_ids(session, [i.match_id for i in wanted.values()])
        if len(known) != len({i.match_id for i in wanted.values()}):
            raise UnknownReferenceError("The match does not exist.")
        existing = await repository.lock_active_mappings(
            session, source_id, MappingEntity.MATCH, sorted(wanted)
        )
        written = 0
        for key, item in sorted(wanted.items()):
            mapping = existing.get(key)
            if mapping is not None and mapping.canonical_id != item.match_id:
                raise MappingConflictError("The reference is already mapped elsewhere.")
            if mapping is None:
                session.add(
                    ExternalMapping(
                        source_id=source_id, entity_type=MappingEntity.MATCH, external_id=key,
                        canonical_id=item.match_id, status=MappingStatus.CONFIRMED,
                        proposed_by=actor, reviewed_by=actor, reviewed_at=reviewed_at,
                        source_record_id=item.source_record_id, note=note,
                    )
                )  # fmt: skip
                written += 1
            elif mapping.status == MappingStatus.PROPOSED:
                mapping.status, mapping.reviewed_by = MappingStatus.CONFIRMED, actor
                mapping.reviewed_at = reviewed_at
                written += 1
        await session.flush()
        return written

    return await _transaction(session, work)


async def _review_mapping(
    session: AsyncSession,
    mapping_id: uuid.UUID,
    status: MappingStatus,
    reviewed_by: str,
    note: str | None,
    now: datetime | None,
) -> ExternalMapping:
    reviewed_at = _now(now)

    async def work() -> ExternalMapping:
        mapping = await repository.lock_mapping(session, mapping_id)
        if mapping is None:
            raise UnknownReferenceError("The mapping does not exist.")
        if (MappingStatus(mapping.status), status) not in _TRANSITIONS:
            raise InvalidMappingTransitionError("This mapping status change is not allowed.")
        mapping.status = status
        mapping.reviewed_by = reviewed_by
        mapping.reviewed_at = reviewed_at
        mapping.note = note if note is not None else mapping.note
        await session.flush()
        return mapping

    return await _transaction(session, work)


async def confirm_mapping(
    session: AsyncSession,
    *,
    mapping_id: uuid.UUID,
    reviewed_by: str,
    note: str | None = None,
    now: datetime | None = None,
) -> ExternalMapping:
    return await _review_mapping(
        session, mapping_id, MappingStatus.CONFIRMED, reviewed_by, note, now
    )


async def reject_mapping(
    session: AsyncSession,
    *,
    mapping_id: uuid.UUID,
    reviewed_by: str,
    note: str | None = None,
    now: datetime | None = None,
) -> ExternalMapping:
    return await _review_mapping(
        session, mapping_id, MappingStatus.REJECTED, reviewed_by, note, now
    )


async def retire_mapping(
    session: AsyncSession,
    *,
    mapping_id: uuid.UUID,
    reviewed_by: str,
    note: str | None = None,
    now: datetime | None = None,
) -> ExternalMapping:
    return await _review_mapping(session, mapping_id, MappingStatus.RETIRED, reviewed_by, note, now)


async def resolve_mapping(
    session: AsyncSession, *, source_id: uuid.UUID, entity_type: MappingEntity, external_id: str
) -> uuid.UUID | None:
    """The canonical id of a confirmed mapping; proposed ones never resolve."""
    return await repository.confirmed_canonical_id(session, source_id, entity_type, external_id)
