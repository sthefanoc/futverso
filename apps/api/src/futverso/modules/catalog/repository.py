"""Catalog queries. Repositories add and flush; they never commit (services own commits)."""

import uuid
from collections.abc import Sequence
from datetime import date

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from futverso.modules.catalog.models import Club, ClubAlias, Competition, Ruleset, Season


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
