"""Catalog queries. Repositories add and flush; they never commit (services own commits)."""

import uuid
from collections.abc import Sequence
from datetime import date

from sqlalchemy import func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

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
)


async def get_competition(session: AsyncSession, competition_id: uuid.UUID) -> Competition | None:
    return await session.get(Competition, competition_id)


async def get_competition_by_slug(session: AsyncSession, slug: str) -> Competition | None:
    return await session.scalar(select(Competition).where(Competition.slug == slug))


async def get_ruleset(session: AsyncSession, ruleset_id: uuid.UUID) -> Ruleset | None:
    return await session.get(Ruleset, ruleset_id)


async def get_ruleset_by_version(
    session: AsyncSession, competition_id: uuid.UUID, version: str
) -> Ruleset | None:
    return await session.scalar(
        select(Ruleset).where(Ruleset.competition_id == competition_id, Ruleset.version == version)
    )


async def get_season(session: AsyncSession, season_id: uuid.UUID) -> Season | None:
    """The season with its competition and ruleset loaded."""
    return await session.scalar(
        select(Season)
        .where(Season.id == season_id)
        .options(selectinload(Season.competition), selectinload(Season.ruleset))
    )


async def get_stage(session: AsyncSession, stage_id: uuid.UUID) -> Stage | None:
    return await session.get(Stage, stage_id)


async def get_participation(
    session: AsyncSession, participation_id: uuid.UUID
) -> Participation | None:
    return await session.get(Participation, participation_id)


async def list_season_stages(session: AsyncSession, season_id: uuid.UUID) -> Sequence[Stage]:
    """Every stage of a season ordered by ``sequence``, ruleset overrides loaded."""
    result = await session.scalars(
        select(Stage)
        .where(Stage.season_id == season_id)
        .options(selectinload(Stage.ruleset_override))
        .order_by(Stage.sequence, Stage.id)
    )
    return result.all()


async def count_stage_members(
    session: AsyncSession, season_id: uuid.UUID
) -> Sequence[tuple[uuid.UUID, str | None, int]]:
    """``(stage_id, group_code, members)`` for every populated stage or group of a season."""
    result = await session.execute(
        select(StageMembership.stage_id, StageMembership.group_code, func.count(StageMembership.id))
        .where(StageMembership.season_id == season_id)
        .group_by(StageMembership.stage_id, StageMembership.group_code)
    )
    return [(stage_id, group_code, members) for stage_id, group_code, members in result.all()]


async def get_club(session: AsyncSession, club_id: uuid.UUID) -> Club | None:
    """The club with its aliases loaded."""
    return await session.scalar(
        select(Club).where(Club.id == club_id).options(selectinload(Club.aliases))
    )


async def find_clubs_by_alias(
    session: AsyncSession, normalized_name: str, on_date: date | None = None
) -> Sequence[Club]:
    """Every club with an alias matching ``normalized_name`` (homonyms included).

    With ``on_date``, only aliases valid on that date (inclusive bounds, open ends match
    any date) count. Ordered by slug for a stable result.
    """
    condition = ClubAlias.normalized_name == normalized_name
    if on_date is not None:
        condition = condition & or_(ClubAlias.valid_from.is_(None), ClubAlias.valid_from <= on_date)
        condition = condition & or_(ClubAlias.valid_to.is_(None), ClubAlias.valid_to >= on_date)
    matching = select(ClubAlias.club_id).where(condition)
    result = await session.scalars(
        select(Club).where(Club.id.in_(matching)).order_by(Club.slug, Club.id)
    )
    return result.all()


# Keyset list queries. ``fetch`` is the number of rows to read (the service asks for one
# more than the page size to know whether a next page exists). ORDER BY and the keyset
# predicate use the same row expression, so paging follows the database collation.


async def list_competitions(
    session: AsyncSession,
    *,
    country_code: str | None,
    category: str | None,
    after: tuple[str, uuid.UUID] | None,
    fetch: int,
) -> Sequence[Competition]:
    """Competitions ordered by ``(slug, id)`` ascending."""
    query = select(Competition)
    if country_code is not None:
        query = query.where(Competition.country_code == country_code)
    if category is not None:
        query = query.where(Competition.category == category)
    if after is not None:
        query = query.where(tuple_(Competition.slug, Competition.id) > tuple_(*after))
    result = await session.scalars(query.order_by(Competition.slug, Competition.id).limit(fetch))
    return result.all()


async def list_seasons(
    session: AsyncSession,
    competition_id: uuid.UUID,
    *,
    status: str | None,
    before: tuple[str, uuid.UUID] | None,
    fetch: int,
) -> Sequence[Season]:
    """Seasons of one competition ordered by ``(label, id)`` descending, rulesets loaded."""
    query = (
        select(Season)
        .where(Season.competition_id == competition_id)
        .options(selectinload(Season.ruleset))
    )
    if status is not None:
        query = query.where(Season.status == status)
    if before is not None:
        query = query.where(tuple_(Season.label, Season.id) < tuple_(*before))
    result = await session.scalars(
        query.order_by(Season.label.desc(), Season.id.desc()).limit(fetch)
    )
    return result.all()


async def list_clubs(
    session: AsyncSession,
    *,
    country_code: str | None,
    state_code: str | None,
    active: bool | None,
    after: tuple[str, uuid.UUID] | None,
    fetch: int,
) -> Sequence[Club]:
    """Clubs ordered by ``(slug, id)`` ascending."""
    query = select(Club)
    if country_code is not None:
        query = query.where(Club.country_code == country_code)
    if state_code is not None:
        query = query.where(Club.state_code == state_code)
    if active is not None:
        query = query.where(Club.active.is_(active))
    if after is not None:
        query = query.where(tuple_(Club.slug, Club.id) > tuple_(*after))
    result = await session.scalars(query.order_by(Club.slug, Club.id).limit(fetch))
    return result.all()


async def list_stages(
    session: AsyncSession,
    season_id: uuid.UUID,
    *,
    stage_type: str | None,
    after: tuple[int, uuid.UUID] | None,
    fetch: int,
) -> Sequence[Stage]:
    """Stages of one season ordered by ``(sequence, id)`` ascending, overrides loaded."""
    query = (
        select(Stage)
        .where(Stage.season_id == season_id)
        .options(selectinload(Stage.ruleset_override))
    )
    if stage_type is not None:
        query = query.where(Stage.type == stage_type)
    if after is not None:
        query = query.where(tuple_(Stage.sequence, Stage.id) > tuple_(*after))
    result = await session.scalars(query.order_by(Stage.sequence, Stage.id).limit(fetch))
    return result.all()


async def group_codes_for_stages(
    session: AsyncSession, stage_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[str]]:
    """Sorted distinct group codes per stage, in one query (stages without groups absent)."""
    if not stage_ids:
        return {}
    result = await session.execute(
        select(StageMembership.stage_id, StageMembership.group_code)
        .where(StageMembership.stage_id.in_(stage_ids), StageMembership.group_code.is_not(None))
        .distinct()
        .order_by(StageMembership.stage_id, StageMembership.group_code)
    )
    groups: dict[uuid.UUID, list[str]] = {}
    for stage_id, group_code in result.all():
        # Never None: the query filters NULL group codes out.
        groups.setdefault(stage_id, []).append(str(group_code))
    return groups


async def list_rounds(
    session: AsyncSession,
    stage_id: uuid.UUID,
    *,
    after: tuple[int, uuid.UUID] | None,
    fetch: int,
) -> Sequence[Round]:
    """Rounds of one stage ordered by ``(sequence, id)`` ascending."""
    query = select(Round).where(Round.stage_id == stage_id)
    if after is not None:
        query = query.where(tuple_(Round.sequence, Round.id) > tuple_(*after))
    result = await session.scalars(query.order_by(Round.sequence, Round.id).limit(fetch))
    return result.all()
