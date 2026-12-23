"""Catalog read services used by the public API (read-only, never commit).

List functions apply the keyset pagination contract of ``futverso.core.pagination``:
they read one row more than the page size and return a cursor for the next page only
when that extra row exists.
"""

import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from futverso.core.errors import NotFoundError
from futverso.core.pagination import InvalidCursorError, decode_cursor, encode_cursor
from futverso.modules.catalog import repository
from futverso.modules.catalog.models import Club, Competition, Season

COMPETITIONS_SCOPE = "competitions:slug-asc"
SEASONS_SCOPE = "seasons:label-desc"
CLUBS_SCOPE = "clubs:slug-asc"


@dataclass(frozen=True, slots=True)
class Page[T]:
    items: Sequence[T]
    next_cursor: str | None


def _keys(
    cursor: str | None, scope: str, filters: Mapping[str, object]
) -> tuple[str, uuid.UUID] | None:
    if cursor is None:
        return None
    first, row_id = decode_cursor(cursor, scope, filters, arity=2)
    try:
        return first, uuid.UUID(row_id)
    except ValueError:
        raise InvalidCursorError from None


def _page[T](
    rows: Sequence[T],
    limit: int,
    scope: str,
    filters: Mapping[str, object],
    key: Callable[[T], tuple[str, uuid.UUID]],
) -> Page[T]:
    items = rows[:limit]
    if len(rows) <= limit:
        return Page(items=items, next_cursor=None)
    first, row_id = key(items[-1])
    return Page(items=items, next_cursor=encode_cursor(scope, filters, [first, str(row_id)]))


async def list_competitions(
    session: AsyncSession,
    *,
    country_code: str | None,
    category: str | None,
    limit: int,
    cursor: str | None,
) -> Page[Competition]:
    filters = {"country_code": country_code, "category": category}
    rows = await repository.list_competitions(
        session,
        country_code=country_code,
        category=category,
        after=_keys(cursor, COMPETITIONS_SCOPE, filters),
        fetch=limit + 1,
    )
    return _page(rows, limit, COMPETITIONS_SCOPE, filters, lambda row: (row.slug, row.id))


async def get_competition(session: AsyncSession, slug: str) -> Competition:
    competition = await repository.get_competition_by_slug(session, slug)
    if competition is None:
        raise NotFoundError("Competition not found.")
    return competition


async def list_competition_seasons(
    session: AsyncSession,
    slug: str,
    *,
    status: str | None,
    limit: int,
    cursor: str | None,
) -> Page[Season]:
    """Seasons of the competition ``slug``; an unknown competition is a 404, not ``[]``."""
    competition = await get_competition(session, slug)
    filters = {"competition": str(competition.id), "status": status}
    rows = await repository.list_seasons(
        session,
        competition.id,
        status=status,
        before=_keys(cursor, SEASONS_SCOPE, filters),
        fetch=limit + 1,
    )
    return _page(rows, limit, SEASONS_SCOPE, filters, lambda row: (row.label, row.id))


async def get_season(session: AsyncSession, season_id: uuid.UUID) -> Season:
    season = await repository.get_season(session, season_id)
    if season is None:
        raise NotFoundError("Season not found.")
    return season


async def list_clubs(
    session: AsyncSession,
    *,
    country_code: str | None,
    state_code: str | None,
    active: bool | None,
    limit: int,
    cursor: str | None,
) -> Page[Club]:
    filters = {"country_code": country_code, "state_code": state_code, "active": active}
    rows = await repository.list_clubs(
        session,
        country_code=country_code,
        state_code=state_code,
        active=active,
        after=_keys(cursor, CLUBS_SCOPE, filters),
        fetch=limit + 1,
    )
    return _page(rows, limit, CLUBS_SCOPE, filters, lambda row: (row.slug, row.id))


async def get_club(session: AsyncSession, club_id: uuid.UUID) -> Club:
    club = await repository.get_club(session, club_id)
    if club is None:
        raise NotFoundError("Club not found.")
    return club
