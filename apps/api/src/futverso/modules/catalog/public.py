"""Read facade of the catalog for other modules (architecture §3).

Other modules never import the catalog's repository, service, queries or rules: they read
what they need through these functions, which return frozen dataclasses.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from futverso.modules.catalog import service
from futverso.modules.catalog.models import (
    Club,
    ClubAlias,
    Competition,
    Participation,
    Round,
    Ruleset,
    Season,
    Stage,
    StageMembership,
    StageType,
    Venue,
)
from futverso.modules.catalog.rules import parse_ruleset_config
from futverso.modules.catalog.structure import StructureIssue


@dataclass(frozen=True, slots=True)
class KnockoutRules:
    legs: int
    away_goals: bool
    extra_time: bool
    penalty_shootout: bool


@dataclass(frozen=True, slots=True)
class StageContext:
    """A stage with the knockout rules of its effective ruleset (override, else season)."""

    id: uuid.UUID
    season_id: uuid.UUID
    type: StageType
    knockout: KnockoutRules | None


async def stage_context(session: AsyncSession, stage_id: uuid.UUID) -> StageContext | None:
    """The stage and its effective knockout rules, or ``None`` when the stage is unknown."""
    stage = await session.scalar(
        select(Stage)
        .where(Stage.id == stage_id)
        .options(
            selectinload(Stage.ruleset_override),
            selectinload(Stage.season).selectinload(Season.ruleset),
        )
    )
    if stage is None:
        return None
    ruleset = stage.ruleset_override or stage.season.ruleset
    knockout = parse_ruleset_config(ruleset.config).knockout
    return StageContext(
        id=stage.id,
        season_id=stage.season_id,
        type=StageType(stage.type),
        knockout=None
        if knockout is None
        else KnockoutRules(
            legs=knockout.legs,
            away_goals=knockout.away_goals,
            extra_time=knockout.extra_time,
            penalty_shootout=knockout.penalty_shootout,
        ),
    )


async def club_ids_for_participations(
    session: AsyncSession, participation_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """``participation_id -> club_id`` for the given participations, in one query."""
    if not participation_ids:
        return {}
    rows = await session.execute(
        select(Participation.id, Participation.club_id).where(
            Participation.id.in_(set(participation_ids))
        )
    )
    return {participation_id: club_id for participation_id, club_id in rows}


async def participation_ids_for_club(session: AsyncSession, club_id: uuid.UUID) -> list[uuid.UUID]:
    """Every participation of the club, in any season (empty for an unknown club)."""
    rows = await session.scalars(
        select(Participation.id).where(Participation.club_id == club_id).order_by(Participation.id)
    )
    return list(rows)


_ENTITIES: dict[str, type[Competition | Season | Stage | Round | Club | Venue]] = {
    "competition": Competition,
    "season": Season,
    "stage": Stage,
    "round": Round,
    "club": Club,
    "venue": Venue,
}
ENTITY_TYPES = frozenset(_ENTITIES)


async def existing_ids(
    session: AsyncSession, entity_type: str, ids: Sequence[uuid.UUID]
) -> set[uuid.UUID]:
    """The ids among ``ids`` that exist as ``entity_type`` (one of ``ENTITY_TYPES``)."""
    model = _ENTITIES[entity_type]
    if not ids:
        return set()
    return set(await session.scalars(select(model.id).where(model.id.in_(set(ids)))))


# Lookups by natural key for the admin CLI and the demo seed (task 02.5a). Each returns
# ids only; writes still go through ``futverso.modules.catalog.service``.


async def competition_id_by_slug(session: AsyncSession, slug: str) -> uuid.UUID | None:
    return await session.scalar(select(Competition.id).where(Competition.slug == slug))


async def ruleset_id_by_version(
    session: AsyncSession, competition_id: uuid.UUID, version: str
) -> uuid.UUID | None:
    return await session.scalar(
        select(Ruleset.id).where(
            Ruleset.competition_id == competition_id, Ruleset.version == version
        )
    )


async def season_id_by_label(
    session: AsyncSession, competition_id: uuid.UUID, label: str
) -> uuid.UUID | None:
    return await session.scalar(
        select(Season.id).where(Season.competition_id == competition_id, Season.label == label)
    )


async def stage_ids_by_slug(session: AsyncSession, season_id: uuid.UUID) -> dict[str, uuid.UUID]:
    rows = await session.execute(select(Stage.slug, Stage.id).where(Stage.season_id == season_id))
    return {slug: stage_id for slug, stage_id in rows}


async def round_ids_by_sequence(session: AsyncSession, stage_id: uuid.UUID) -> dict[int, uuid.UUID]:
    rows = await session.execute(select(Round.sequence, Round.id).where(Round.stage_id == stage_id))
    return {sequence: round_id for sequence, round_id in rows}


async def club_ids_by_slug(session: AsyncSession, slugs: Sequence[str]) -> dict[str, uuid.UUID]:
    if not slugs:
        return {}
    rows = await session.execute(select(Club.slug, Club.id).where(Club.slug.in_(set(slugs))))
    return {slug: club_id for slug, club_id in rows}


async def venue_ids_by_slug(session: AsyncSession, slugs: Sequence[str]) -> dict[str, uuid.UUID]:
    if not slugs:
        return {}
    rows = await session.execute(select(Venue.slug, Venue.id).where(Venue.slug.in_(set(slugs))))
    return {slug: venue_id for slug, venue_id in rows}


async def club_alias_names(session: AsyncSession, club_id: uuid.UUID) -> set[str]:
    """The normalized names of the club's aliases."""
    rows = await session.scalars(
        select(ClubAlias.normalized_name).where(ClubAlias.club_id == club_id)
    )
    return set(rows)


async def participation_ids_by_club(
    session: AsyncSession, season_id: uuid.UUID
) -> dict[uuid.UUID, uuid.UUID]:
    """``club_id -> participation_id`` for the season."""
    rows = await session.execute(
        select(Participation.club_id, Participation.id).where(Participation.season_id == season_id)
    )
    return {club_id: participation_id for club_id, participation_id in rows}


async def stage_member_ids(session: AsyncSession, stage_id: uuid.UUID) -> set[uuid.UUID]:
    """The participation ids that are members of the stage."""
    rows = await session.scalars(
        select(StageMembership.participation_id).where(StageMembership.stage_id == stage_id)
    )
    return set(rows)


async def check_season_structure(
    session: AsyncSession, season_id: uuid.UUID
) -> list[StructureIssue]:
    """The season's structure issues (read-only): ingestion reports them after a
    publication (ADR-024). Raises the catalog's ``UnknownReferenceError`` for an unknown
    season."""
    return await service.check_season_structure(session, season_id)
