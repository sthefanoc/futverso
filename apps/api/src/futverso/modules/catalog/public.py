"""Read facade of the catalog for other modules (architecture §3).

Other modules never import the catalog's repository, service, queries or rules: they read
what they need through these functions, which return frozen dataclasses.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from futverso.modules.catalog import service
from futverso.modules.catalog.models import (
    Club,
    ClubAlias,
    Competition,
    Participation,
    ParticipationStatus,
    Round,
    Ruleset,
    Season,
    SeasonStatus,
    Stage,
    StageMembership,
    StageType,
    Venue,
)
from futverso.modules.catalog.rules import RulesetConfigV1, parse_ruleset_config
from futverso.modules.catalog.structure import StageInput, StructureIssue, check_structure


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


# Coverage (task 03.5a, ADR-026): every fact the coverage report needs about one season.


@dataclass(frozen=True, slots=True)
class MemberFact:
    participation_id: uuid.UUID
    group_code: str | None
    active: bool  # the participation's status is ``active``


@dataclass(frozen=True, slots=True)
class StageFacts:
    """A stage with what its effective ruleset says about its schedule."""

    id: uuid.UUID
    slug: str
    type: StageType
    sequence: int
    ruleset_id: uuid.UUID  # the effective ruleset: the override or the season's
    expected: int | None  # ``scheduled_games_expected``
    legs: int | None  # knockout legs, when the ruleset has knockout rules
    cards_required: bool  # a tie-breaker needs card data
    members: tuple[MemberFact, ...]
    rounds: int


@dataclass(frozen=True, slots=True)
class SeasonFacts:
    id: uuid.UUID
    competition: str  # the competition's slug
    label: str
    status: SeasonStatus
    stages: tuple[StageFacts, ...]  # by sequence
    structure_issues: tuple[StructureIssue, ...]


_CARD_TIE_BREAKERS = {"red_cards", "yellow_cards"}


def _cards_required(config: RulesetConfigV1) -> bool:
    return bool(_CARD_TIE_BREAKERS & set(config.tie_breakers)) or any(
        "cards" in needs for needs in config.data_requirements.values()
    )


async def season_facts(session: AsyncSession, season_id: uuid.UUID) -> SeasonFacts | None:
    """The season's stages, effective rulesets, members and round counts, and its
    structure issues (``check_structure``). ``None`` for an unknown season. Four queries."""
    found = (
        await session.execute(
            select(Competition.slug, Season.label, Season.status, Ruleset.id, Ruleset.config)
            .join(Competition, Competition.id == Season.competition_id)
            .join(Ruleset, Ruleset.id == Season.ruleset_id)
            .where(Season.id == season_id)
        )
    ).one_or_none()
    if found is None:
        return None
    competition, label, status, season_ruleset_id, season_config = found
    stages = (
        await session.execute(
            select(Stage, Ruleset.config)
            .outerjoin(Ruleset, Ruleset.id == Stage.ruleset_id)
            .where(Stage.season_id == season_id)
            .order_by(Stage.sequence)
        )
    ).all()
    members: dict[uuid.UUID, list[MemberFact]] = {}
    for stage_id, participation_id, group_code, participation_status in await session.execute(
        select(
            StageMembership.stage_id, StageMembership.participation_id,
            StageMembership.group_code, Participation.status,
        )
        .join(Participation, Participation.id == StageMembership.participation_id)
        .where(StageMembership.season_id == season_id)
        .order_by(StageMembership.participation_id)
    ):  # fmt: skip
        members.setdefault(stage_id, []).append(
            MemberFact(
                participation_id, group_code, participation_status == ParticipationStatus.ACTIVE
            )
        )
    rounds: dict[uuid.UUID, int] = {
        stage_id: count
        for stage_id, count in await session.execute(
            select(Round.stage_id, func.count())
            .join(Stage, Stage.id == Round.stage_id)
            .where(Stage.season_id == season_id)
            .group_by(Round.stage_id)
        )
    }
    default = parse_ruleset_config(season_config)
    facts: list[StageFacts] = []
    inputs: list[StageInput] = []
    for stage, override in stages:
        config = default if stage.ruleset_id is None else parse_ruleset_config(override)
        stage_members = tuple(members.get(stage.id, ()))
        groups: dict[str | None, int] = {}
        for member in stage_members:
            groups[member.group_code] = groups.get(member.group_code, 0) + 1
        stage_type = StageType(stage.type)
        facts.append(
            StageFacts(
                id=stage.id, slug=stage.slug, type=stage_type, sequence=stage.sequence,
                ruleset_id=stage.ruleset_id or season_ruleset_id,
                expected=config.scheduled_games_expected,
                legs=None if config.knockout is None else config.knockout.legs,
                cards_required=_cards_required(config), members=stage_members,
                rounds=rounds.get(stage.id, 0),
            )
        )  # fmt: skip
        inputs.append(StageInput(stage.slug, stage_type, stage.sequence, config, groups))
    return SeasonFacts(
        id=season_id, competition=competition, label=label, status=SeasonStatus(status),
        stages=tuple(facts), structure_issues=tuple(check_structure(inputs)),
    )  # fmt: skip
