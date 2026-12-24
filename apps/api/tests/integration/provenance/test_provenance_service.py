"""Sources, licence reviews, observations and mappings (02.4a, ADR-018). Fictional data."""

import hashlib
import uuid
from collections.abc import Coroutine
from datetime import date, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.catalog import service as catalog_service
from futverso.modules.catalog.errors import UnknownReferenceError as CatalogUnknownReferenceError
from futverso.modules.provenance import service
from futverso.modules.provenance.errors import (
    InvalidMappingTransitionError,
    MappingConflictError,
    ProvenanceValidationError,
    SlugConflictError,
    SourceUsageNotPermittedError,
    UnknownReferenceError,
)
from futverso.modules.provenance.models import (
    ExternalMapping,
    LicenceStatus,
    MappingEntity,
    MappingStatus,
    SourceKind,
    SourceRecord,
)
from futverso.modules.provenance.rules import canonical_payload
from futverso.modules.provenance.service import SourceUses
from tests.integration.matches.builders import create_match, make_league
from tests.integration.provenance.builders import (
    ACQUIRED,
    NOW,
    PAYLOAD,
    PUBLISHABLE,
    observe,
    synthetic_source,
)

REVIEWED_ON = date(2031, 8, 1)
REVIEWER = "admin:licencas"


async def _pending(session: AsyncSession, slug: str = "fonte-pendente") -> uuid.UUID:
    source = await service.register_source(
        session, slug=slug, name="Fonte pendente", kind=SourceKind.API,
        homepage_url="https://api.example/",
    )  # fmt: skip
    return source.id


async def _review(
    session: AsyncSession, source_id: uuid.UUID, status: LicenceStatus, **kwargs: object
) -> None:
    await service.review_source_terms(
        session, source_id=source_id, status=status, reviewed_by=REVIEWER,
        reviewed_on=REVIEWED_ON, **kwargs,  # pyright: ignore[reportArgumentType]
    )  # fmt: skip


async def test_a_new_source_is_pending_with_every_use_off(session: AsyncSession) -> None:
    source = await service.register_source(
        session, slug="fonte-nova", name="Fonte nova", kind=SourceKind.OFFICIAL
    )
    assert source.licence_status == LicenceStatus.PENDING
    assert not source.allows_storage
    assert not source.allows_display
    with pytest.raises(SlugConflictError):
        await service.register_source(
            session, slug="fonte-nova", name="Outra", kind=SourceKind.OFFICIAL
        )
    with pytest.raises(ProvenanceValidationError):  # longer than the column (DataError)
        await service.register_source(session, slug="a" * 81, name="A", kind=SourceKind.API)
    with pytest.raises(ProvenanceValidationError):  # only synthetic sources skip the review
        await service.register_source(
            session,
            slug="fonte-x",
            name="X",
            kind=SourceKind.DATASET,
            synthetic_uses=PUBLISHABLE,
        )


async def test_a_synthetic_source_uses_only_example_urls(session: AsyncSession) -> None:
    source = await synthetic_source(session)
    source_id = source.id
    assert source.licence_status == LicenceStatus.APPROVED
    assert (source.allows_storage, source.allows_display, source.allows_ml) == (True, True, False)
    with pytest.raises(ProvenanceValidationError):
        await service.register_source(
            session, slug="fonte-y", name="Y", kind=SourceKind.DATASET, is_synthetic=True,
            terms_url="https://dados.invalid/termos",
        )  # fmt: skip
    with pytest.raises(ProvenanceValidationError):
        await _review(
            session, source_id, LicenceStatus.APPROVED, terms_url="https://dados.invalid/t"
        )


async def test_licence_review(session: AsyncSession) -> None:
    source_id = await _pending(session)
    with pytest.raises(ProvenanceValidationError):  # approval needs the terms reviewed
        await _review(session, source_id, LicenceStatus.APPROVED, uses=PUBLISHABLE)
    with pytest.raises(ProvenanceValidationError):  # uses only with approval
        await _review(session, source_id, LicenceStatus.PENDING, uses=PUBLISHABLE)
    with pytest.raises(UnknownReferenceError):
        await _review(session, uuid.uuid4(), LicenceStatus.REJECTED)

    approved = await service.review_source_terms(
        session, source_id=source_id, status=LicenceStatus.APPROVED, reviewed_by=REVIEWER,
        reviewed_on=REVIEWED_ON, uses=SourceUses(storage=True, display=True, derived=True),
        terms_url="https://api.example/termos", attribution="Dados: Fonte pendente",
        raw_retention_days=30, note="Revisão fictícia",
    )  # fmt: skip
    assert (approved.allows_derived, approved.allows_fantasy) == (True, False)
    assert (approved.terms_reviewed_by, approved.raw_retention_days) == (REVIEWER, 30)

    await _review(session, source_id, LicenceStatus.REJECTED)
    await session.refresh(approved)
    assert approved.licence_status == LicenceStatus.REJECTED
    assert (approved.allows_storage, approved.allows_display, approved.allows_derived) == (
        False,
        False,
        False,
    )


async def test_observations_are_deduplicated_by_canonical_checksum(session: AsyncSession) -> None:
    source = await synthetic_source(session)
    source_id = source.id
    first = await observe(session, source_id)
    reordered = await observe(session, source_id, payload=dict(reversed(list(PAYLOAD.items()))))
    assert reordered.id == first.id
    assert first.checksum == hashlib.sha256(canonical_payload(PAYLOAD)).hexdigest()
    assert first.payload == PAYLOAD
    other = await observe(session, source_id, payload={**PAYLOAD, "gols": [2, 0]})
    assert other.id != first.id
    assert await session.scalar(select(func.count()).select_from(SourceRecord)) == 2


async def test_observation_rules(session: AsyncSession) -> None:
    source = await synthetic_source(session)
    source_id = source.id
    with pytest.raises(ProvenanceValidationError):  # the checksum must match the payload
        await observe(session, source_id, checksum="0" * 64)
    with pytest.raises(ProvenanceValidationError):  # neither payload nor checksum
        await observe(session, source_id, payload=None)
    with pytest.raises(ProvenanceValidationError):
        await observe(session, source_id, payload=None, checksum="ABC")
    with pytest.raises(ProvenanceValidationError):  # beyond the clock skew allowance
        await observe(session, source_id, acquired_at=NOW + timedelta(minutes=6))
    with pytest.raises(ProvenanceValidationError):
        await observe(session, source_id, acquired_at=datetime(2031, 8, 9))
    with pytest.raises(ProvenanceValidationError):  # 256 KiB cap on the canonical form
        await observe(session, source_id, payload={"x": "a" * 262_144})
    # Under the canonical cap but wider as jsonb text ("0, 0, ..."): still stored.
    wide = await observe(session, source_id, "larga", payload={"x": [0] * 100_000})
    assert wide.payload is not None
    with pytest.raises(ProvenanceValidationError):
        await observe(session, source_id, payload={"x": float("nan")})
    with pytest.raises(ProvenanceValidationError):  # no query string: never a credential
        await observe(session, source_id, reference_uri="https://dados.example/p?token=x")
    with pytest.raises(ProvenanceValidationError):
        await observe(session, source_id, external_id=" partida ")
    with pytest.raises(UnknownReferenceError):
        await observe(session, uuid.uuid4())
    record = await observe(session, source_id, reference_uri="https://dados.example/p/1")
    assert record.reference_uri == "https://dados.example/p/1"


async def test_the_licence_gates_what_is_stored(session: AsyncSession) -> None:
    pending = await _pending(session)
    with pytest.raises(SourceUsageNotPermittedError):  # no storage without approval
        await observe(session, pending)
    checksum = hashlib.sha256(b"fictional").hexdigest()
    record = await observe(session, pending, payload=None, checksum=checksum)
    assert (record.payload, record.checksum) == (None, checksum)

    no_storage_id = (
        await synthetic_source(session, "sem-armazenamento", SourceUses(display=True))
    ).id
    with pytest.raises(SourceUsageNotPermittedError):
        await observe(session, no_storage_id)

    await _review(session, pending, LicenceStatus.REJECTED)
    with pytest.raises(SourceUsageNotPermittedError):  # a rejected source accepts nothing
        await observe(session, pending, payload=None, checksum="1" * 64)


async def test_purging_payloads_keeps_the_checksums(session: AsyncSession) -> None:
    source = await synthetic_source(session)
    source_id = source.id
    old = await observe(session, source_id, "antiga", acquired_at=ACQUIRED - timedelta(days=40))
    recent = await observe(session, source_id, "recente")
    cutoff = ACQUIRED - timedelta(days=30)

    assert await service.purge_payloads(session, source_id=source_id, acquired_before=cutoff) == 1
    await session.refresh(old)
    await session.refresh(recent)
    assert (old.payload, old.payload_purged_at is not None) == (None, True)
    assert len(old.checksum) == 64
    assert recent.payload == PAYLOAD

    await _review(session, source_id, LicenceStatus.REJECTED)  # purging is always allowed
    purged = await service.purge_payloads(
        session, source_id=source_id, acquired_before=NOW, now=NOW
    )
    assert purged == 1
    assert await service.purge_payloads(session, source_id=source_id, acquired_before=NOW) == 0
    with pytest.raises(ProvenanceValidationError):
        await service.purge_payloads(
            session,
            source_id=source_id,
            acquired_before=datetime(2031, 1, 1),
        )
    with pytest.raises(UnknownReferenceError):
        await service.purge_payloads(session, source_id=uuid.uuid4(), acquired_before=NOW)
    with pytest.raises(ProvenanceValidationError):
        await service.purge_payloads(
            session,
            source_id=source_id,
            acquired_before=NOW,
            now=datetime(2031, 9, 1),
        )


async def test_mapping_lifecycle(session: AsyncSession) -> None:
    source = await synthetic_source(session)
    source_id = source.id
    club = await catalog_service.create_club(
        session, slug="clube-mapeado", canonical_name="Clube Mapeado", country_code="BR"
    )
    league = await make_league(session)
    a, b = league.members[:2]
    match_id = await create_match(session, league.stage_id, a, b)
    club_id, record_id = club.id, (await observe(session, source_id)).id

    def propose(
        entity: MappingEntity, canonical: uuid.UUID, external_id: str = "clube-1"
    ) -> Coroutine[Any, Any, ExternalMapping]:
        return service.propose_mapping(
            session, source_id=source_id, entity_type=entity, external_id=external_id,
            canonical_id=canonical, proposed_by="ingestao:teste", source_record_id=record_id,
        )  # fmt: skip

    with pytest.raises(UnknownReferenceError):
        await propose(MappingEntity.CLUB, uuid.uuid4())
    other_source = (await synthetic_source(session, "outra-fonte")).id
    foreign_record = (await observe(session, other_source)).id
    with pytest.raises(UnknownReferenceError):  # the evidence must come from the same source
        await service.propose_mapping(
            session, source_id=source_id, entity_type=MappingEntity.CLUB, external_id="c-9",
            canonical_id=club_id, proposed_by="ingestao:teste", source_record_id=foreign_record,
        )  # fmt: skip
    with pytest.raises(UnknownReferenceError):  # a club id is not a match id
        await propose(MappingEntity.MATCH, club_id)
    club_status = (await propose(MappingEntity.CLUB, club_id)).status
    stage_status = (await propose(MappingEntity.STAGE, league.stage_id, "fase-1")).status
    mapping_id = (await propose(MappingEntity.MATCH, match_id)).id
    with pytest.raises(MappingConflictError):
        await propose(MappingEntity.MATCH, match_id)

    key = {"source_id": source_id, "entity_type": MappingEntity.MATCH, "external_id": "clube-1"}
    assert await service.resolve_mapping(session, **key) is None  # proposals never resolve
    confirmed = await service.confirm_mapping(
        session, mapping_id=mapping_id, reviewed_by=REVIEWER, now=NOW
    )
    assert (confirmed.status, confirmed.reviewed_at) == (MappingStatus.CONFIRMED, NOW)
    assert await service.resolve_mapping(session, **key) == match_id
    with pytest.raises(InvalidMappingTransitionError):
        await service.reject_mapping(session, mapping_id=mapping_id, reviewed_by=REVIEWER)

    await service.retire_mapping(
        session, mapping_id=mapping_id, reviewed_by=REVIEWER, note="Substituído"
    )
    assert await service.resolve_mapping(session, **key) is None
    replacement_id = (await propose(MappingEntity.MATCH, match_id)).id  # history rows stay
    rejected = await service.reject_mapping(
        session, mapping_id=replacement_id, reviewed_by=REVIEWER
    )
    assert rejected.status == MappingStatus.REJECTED
    with pytest.raises(InvalidMappingTransitionError):
        await service.confirm_mapping(session, mapping_id=replacement_id, reviewed_by=REVIEWER)
    with pytest.raises(UnknownReferenceError):
        await service.confirm_mapping(session, mapping_id=uuid.uuid4(), reviewed_by=REVIEWER)
    assert stage_status == club_status == MappingStatus.PROPOSED

    await _review(session, source_id, LicenceStatus.REJECTED)
    with pytest.raises(SourceUsageNotPermittedError):
        await propose(MappingEntity.STAGE, league.stage_id, "fase-2")


async def test_club_alias_names_its_source(session: AsyncSession) -> None:
    source = await synthetic_source(session)
    source_id = source.id
    club = await catalog_service.create_club(
        session, slug="clube-ficticio", canonical_name="Clube Fictício", country_code="BR"
    )
    alias = await catalog_service.add_club_alias(
        session, club_id=club.id, name="C. Fictício", source_id=source_id
    )
    assert alias.source_id == source_id
    with pytest.raises(CatalogUnknownReferenceError):
        await catalog_service.add_club_alias(
            session, club_id=club.id, name="Fictício FC", source_id=uuid.uuid4()
        )


async def test_batch_observations_deduplicate_and_keep_input_order(session: AsyncSession) -> None:
    source_id = (await synthetic_source(session)).id
    batch = [
        service.Observation("match", "partida-1", {"gols": [1, 0]}),
        service.Observation("match", "partida-2", {"gols": [2, 2]}),
        service.Observation("match", "partida-1", {"gols": [1, 0]}),  # identical: stored once
        service.Observation("match", "partida-1", {"gols": [3, 0]}),  # a new observation
    ]
    first = await service.record_observations(
        session, source_id=source_id, acquired_at=ACQUIRED, observations=batch, now=NOW
    )
    assert [r.external_id for r in first] == ["partida-1", "partida-2", "partida-1", "partida-1"]
    assert first[0].id == first[2].id != first[3].id
    again = await service.record_observations(
        session, source_id=source_id, acquired_at=ACQUIRED, observations=batch[:2], now=NOW
    )
    assert [r.id for r in again] == [first[0].id, first[1].id]
    assert await session.scalar(select(func.count()).select_from(SourceRecord)) == 3
    assert (
        await service.record_observations(
            session, source_id=source_id, acquired_at=ACQUIRED, observations=[], now=NOW
        )
        == []
    )


async def test_batch_observations_follow_the_licence(session: AsyncSession) -> None:
    pending = (await synthetic_source(session, slug="fonte-pendente", uses=None)).id
    batch = [service.Observation("match", "partida-1", PAYLOAD)]
    with pytest.raises(SourceUsageNotPermittedError):
        await service.record_observations(
            session, source_id=pending, acquired_at=ACQUIRED, observations=batch, now=NOW
        )
    with pytest.raises(ProvenanceValidationError):
        await service.record_observations(
            session, source_id=pending, acquired_at=NOW + timedelta(hours=1),
            observations=batch, now=NOW,
        )  # fmt: skip
    with pytest.raises(UnknownReferenceError):
        await service.record_observations(
            session, source_id=uuid.uuid4(), acquired_at=ACQUIRED, observations=batch, now=NOW
        )
    assert await session.scalar(select(func.count()).select_from(SourceRecord)) == 0
