"""Fictional ingestion builders (03.1). Every URL uses the reserved .example domain."""

import asyncio
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.catalog import service as catalog
from futverso.modules.catalog.models import StageType
from futverso.modules.ingestion import reconcile as reconcile_service
from futverso.modules.ingestion import service
from futverso.modules.ingestion.contract import (
    FootballProvider,
    IssueCode,
    Page,
    ProviderError,
    ProviderMatchDTO,
    StagedItem,
)
from futverso.modules.ingestion.models import (
    IngestionIssue,
    IngestionRun,
    IssueResolution,
    ReconcileOutcome,
    StagingReconciliation,
    StagingRecord,
)
from futverso.modules.ingestion.reconcile import ReconcileReport
from futverso.modules.ingestion.reconciliation import to_state
from futverso.modules.ingestion.service import RunReport
from futverso.modules.ingestion.synthetic_csv import SyntheticCsvProvider
from futverso.modules.matches.models import ReleaseCause
from futverso.modules.matches.service import NewMatch, publish_release
from futverso.modules.provenance import service as provenance
from futverso.modules.provenance.models import MappingEntity, Source, SourceKind, SourceRecord
from futverso.modules.provenance.service import SourceUses
from tests.fixtures.catalog import COUNTRY, league_config
from tests.integration.catalog.structure_builders import make_season

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "ingestion"
LEAGUE = FIXTURES / "synthetic-league-2033.csv"
UPDATE = FIXTURES / "synthetic-league-2033-update.csv"
INVALID = FIXTURES / "synthetic-invalid-rows.csv"
DUPLICATES = FIXTURES / "synthetic-duplicates.csv"
SLUG = "futverso-synthetic-feed"
NOW = datetime(2033, 6, 1, 12, 0, tzinfo=UTC)
ACTOR = "ingestion:test"
STORED = SourceUses(storage=True, display=True)


async def feed_source(
    session: AsyncSession, *, uses: SourceUses | None = STORED, synthetic: bool = True
) -> Source:
    """The fictional feed; ``uses=None`` leaves it pending, ``synthetic=False`` makes it
    a (still fictional) non-synthetic source."""
    return await provenance.register_source(
        session,
        slug=SLUG,
        name="Feed fictício",
        kind=SourceKind.DATASET,
        homepage_url="https://feed.futverso.example/",
        terms_url="https://feed.futverso.example/termos",
        is_synthetic=synthetic,
        synthetic_uses=uses if synthetic else None,
    )


def csv_provider(path: Path = LEAGUE, page_size: int = 200) -> SyntheticCsvProvider:
    return SyntheticCsvProvider(path, source_slug=SLUG, page_size=page_size)


async def sync(
    session: AsyncSession,
    source_id: uuid.UUID,
    provider: FootballProvider | None = None,
    *,
    resume_run_id: uuid.UUID | None = None,
    max_pages: int | None = None,
    max_issues: int = service.MAX_ISSUES,
    season_ref: str = "2033",
) -> RunReport:
    return await service.sync(
        session,
        provider=provider or csv_provider(),
        source_id=source_id,
        season_ref=season_ref,
        actor=ACTOR,
        resume_run_id=resume_run_id,
        max_pages=max_pages,
        max_issues=max_issues,
        now=NOW,
    )


async def counts(session: AsyncSession) -> dict[str, int]:
    await session.rollback()
    tables = {
        "runs": IngestionRun,
        "staged": StagingRecord,
        "issues": IngestionIssue,
        "records": SourceRecord,
    }
    return {
        name: await session.scalar(select(func.count()).select_from(model)) or 0
        for name, model in tables.items()
    }


class FailingProvider:
    """Delegates to ``inner`` and raises ``error`` when asked for page ``fail_on`` (1-based)."""

    def __init__(self, inner: SyntheticCsvProvider, fail_on: int, error: ProviderError) -> None:
        self.inner, self.fail_on, self.error, self.calls = inner, fail_on, error, 0
        self.source_slug = inner.source_slug
        self.capabilities = inner.capabilities
        self.list_competitions = inner.list_competitions
        self.list_seasons = inner.list_seasons

    async def fetch_matches(
        self, season_ref: str, cursor: str | None, updated_since: datetime | None
    ) -> Page[StagedItem]:
        self.calls += 1
        if self.calls == self.fail_on:
            raise self.error
        return await self.inner.fetch_matches(season_ref, cursor, updated_since)


class GatedProvider(FailingProvider):
    """Pauses inside its first fetch until ``release`` is set (``entered`` says it is in)."""

    def __init__(self, inner: SyntheticCsvProvider) -> None:
        super().__init__(inner, fail_on=0, error=ProviderError("unused"))
        self.entered, self.release = asyncio.Event(), asyncio.Event()

    async def fetch_matches(
        self, season_ref: str, cursor: str | None, updated_since: datetime | None
    ) -> Page[StagedItem]:
        self.entered.set()
        await self.release.wait()
        return await super().fetch_matches(season_ref, cursor, updated_since)


# Reconciliation (03.3a): the canonical side of the fictional feed, and its mappings.
CONFLICTS = FIXTURES / "synthetic-league-2033-conflicts.csv"
COMPETITION_REF, SEASON_REF, STAGE_REF = "liga-ficticia-ingestao", "2033", "pontos-corridos"
CLUBS = [f"ext-club-{n:02d}" for n in range(1, 7)]
VENUES = [f"estadio-{club}" for club in CLUBS]
ROUNDS = [f"r{n:02d}" for n in range(1, 11)]


@dataclass(frozen=True, slots=True)
class World:
    """Canonical ids of the fictional season the feed describes, by external reference."""

    season_id: uuid.UUID
    stage_id: uuid.UUID
    rounds: dict[str, uuid.UUID]
    clubs: dict[str, uuid.UUID]
    participations: dict[str, uuid.UUID]
    venues: dict[str, uuid.UUID]

    def keys(self) -> dict[tuple[MappingEntity, str], uuid.UUID]:
        season = f"{COMPETITION_REF}/{SEASON_REF}"
        stage = f"{season}/{STAGE_REF}"
        return {
            (MappingEntity.SEASON, season): self.season_id,
            (MappingEntity.STAGE, stage): self.stage_id,
            **{(MappingEntity.ROUND, f"{stage}/{ref}"): id_ for ref, id_ in self.rounds.items()},
            **{(MappingEntity.CLUB, ref): id_ for ref, id_ in self.clubs.items()},
            **{(MappingEntity.VENUE, ref): id_ for ref, id_ in self.venues.items()},
        }


async def make_world(session: AsyncSession) -> World:
    season = await make_season(
        session, slug=COMPETITION_REF, config=league_config(6), label=SEASON_REF
    )
    season_id = season.id
    stage = await catalog.create_stage(
        session, season_id=season_id, slug=STAGE_REF, name="Pontos corridos",
        type=StageType.LEAGUE, sequence=1,
    )  # fmt: skip
    stage_id = stage.id
    rounds: dict[str, uuid.UUID] = {}
    for sequence, ref in enumerate(ROUNDS, start=1):
        rounds[ref] = (
            await catalog.create_round(
                session, stage_id=stage_id, sequence=sequence, label=f"Rodada {sequence}"
            )
        ).id
    clubs: dict[str, uuid.UUID] = {}
    participations: dict[str, uuid.UUID] = {}
    venues: dict[str, uuid.UUID] = {}
    for n, ref in enumerate(CLUBS, start=1):
        clubs[ref] = (
            await catalog.create_club(
                session, slug=f"clube-ingestao-{n:02d}", canonical_name=f"Clube Ingestão {n}",
                country_code=COUNTRY,
            )
        ).id  # fmt: skip
        participations[ref] = (
            await catalog.create_participation(session, season_id=season_id, club_id=clubs[ref])
        ).id
        await catalog.add_stage_member(
            session, stage_id=stage_id, participation_id=participations[ref]
        )
        venues[VENUES[n - 1]] = (
            await catalog.create_venue(
                session, slug=f"estadio-ingestao-{n:02d}", name=f"Estádio Fictício {n}",
                country_code=COUNTRY,
            )
        ).id  # fmt: skip
    return World(season_id, stage_id, rounds, clubs, participations, venues)


async def map_refs(
    session: AsyncSession,
    source_id: uuid.UUID,
    refs: dict[tuple[MappingEntity, str], uuid.UUID],
    *,
    proposed_only: frozenset[str] = frozenset(),
) -> None:
    """Maps each reference, confirmed unless its key is in ``proposed_only``."""
    for (entity, key), canonical_id in refs.items():
        mapping = await provenance.propose_mapping(
            session, source_id=source_id, entity_type=entity, external_id=key,
            canonical_id=canonical_id, proposed_by=ACTOR,
        )  # fmt: skip
        if key not in proposed_only:
            await provenance.confirm_mapping(session, mapping_id=mapping.id, reviewed_by=ACTOR)


async def reconcile(session: AsyncSession, source_id: uuid.UUID, **kwargs: Any) -> ReconcileReport:
    return await reconcile_service.reconcile(
        session, source_id=source_id, season_ref=SEASON_REF, actor=ACTOR, now=NOW, **kwargs
    )


async def publish_new(session: AsyncSession, source_id: uuid.UUID, world: World) -> int:
    """Publishes every ``new`` verdict as 03.4 will (in tests only) and confirms a match
    mapping for each; returns how many were published."""
    await session.rollback()
    rows = (
        await session.execute(
            select(StagingRecord, StagingReconciliation)
            .join(StagingReconciliation)
            .where(StagingReconciliation.outcome == ReconcileOutcome.NEW)
        )
    ).all()
    planned: list[tuple[str, NewMatch]] = []
    for record, verdict in rows:
        dto = ProviderMatchDTO.model_validate(record.normalized_payload)
        venue = world.venues.get(dto.venue_ref or "")
        planned.append((
            record.external_id,
            NewMatch(
                stage_id=world.stage_id,
                home_participation_id=world.participations[dto.home_ref],
                away_participation_id=world.participations[dto.away_ref],
                state=to_state(dto, venue), observed_at=NOW,
                round_id=world.rounds[dto.round_ref or ""], leg=dto.leg,
                slot=verdict.planned_slot,
            ),
        ))  # fmt: skip
    if not planned:
        return 0
    result = await publish_release(
        session, cause=ReleaseCause.MANUAL, created_by=ACTOR,
        changes=[change for _, change in planned],
    )  # fmt: skip
    refs = {
        (MappingEntity.MATCH, external_id): match_id
        for (external_id, _), match_id in zip(planned, result.match_ids, strict=True)
    }
    await map_refs(session, source_id, refs)
    return len(planned)


async def open_issues(session: AsyncSession, code: IssueCode | None = None) -> list[IngestionIssue]:
    await session.rollback()
    query = select(IngestionIssue).where(IngestionIssue.resolution == IssueResolution.OPEN)
    if code is not None:
        query = query.where(IngestionIssue.code == code)
    return list((await session.scalars(query.order_by(IngestionIssue.record_ref))).all())


async def states(session: AsyncSession) -> dict[str, int]:
    """Validation states of every staged record."""
    await session.rollback()
    rows = await session.execute(
        select(StagingRecord.validation_state, func.count()).group_by(
            StagingRecord.validation_state
        )
    )
    return {row[0]: row[1] for row in rows}
