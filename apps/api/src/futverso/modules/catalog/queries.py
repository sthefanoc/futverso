"""Catalog read services used by the public API (read-only, never commit).

List functions apply the keyset pagination contract of ``futverso.core.pagination``:
they read one row more than the page size and return a cursor for the next page only
when that extra row exists.
"""

import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy.ext.asyncio import AsyncSession

from futverso.core.errors import NotFoundError
from futverso.core.pagination import InvalidCursorError, decode_cursor, encode_cursor
from futverso.modules.catalog import repository
from futverso.modules.catalog.models import Club, Competition, Round, Ruleset, Season, Stage

COMPETITIONS_SCOPE = "competitions:slug-asc"
SEASONS_SCOPE = "seasons:label-desc"
CLUBS_SCOPE = "clubs:slug-asc"
STAGES_SCOPE = "stages:sequence-asc"
ROUNDS_SCOPE = "rounds:sequence-asc"

# ``sequence`` is a positive smallint. Cursor keys are strings, so they are parsed
# strictly: bare ``int()`` would also accept " 5", "+5", "05" and non-ASCII digits.
_SEQUENCE_KEY = re.compile(r"[1-9][0-9]{0,4}")
_SMALLINT_MAX = 32767


@dataclass(frozen=True, slots=True)
class Page[T]:
    items: Sequence[T]
    next_cursor: str | None


def _text(value: str) -> str:
    return value


def _sequence(value: str) -> int:
    """A cursor ``sequence`` key: ASCII digits, no sign or leading zero, within smallint."""
    if _SEQUENCE_KEY.fullmatch(value) is None or int(value) > _SMALLINT_MAX:
        raise InvalidCursorError
    return int(value)


def _keys[K](
    cursor: str | None,
    scope: str,
    filters: Mapping[str, object],
    parse_first: Callable[[str], K],
) -> tuple[K, uuid.UUID] | None:
    if cursor is None:
        return None
    first, row_id = decode_cursor(cursor, scope, filters, arity=2)
    try:
        return parse_first(first), uuid.UUID(row_id)
    except ValueError:
        raise InvalidCursorError from None


def _page[T](
    rows: Sequence[T],
    limit: int,
    scope: str,
    filters: Mapping[str, object],
    key: Callable[[T], tuple[str | int, uuid.UUID]],
) -> Page[T]:
    items = rows[:limit]
    if len(rows) <= limit:
        return Page(items=items, next_cursor=None)
    first, row_id = key(items[-1])
    return Page(items=items, next_cursor=encode_cursor(scope, filters, [str(first), str(row_id)]))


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
        after=_keys(cursor, COMPETITIONS_SCOPE, filters, _text),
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
        before=_keys(cursor, SEASONS_SCOPE, filters, _text),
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
        after=_keys(cursor, CLUBS_SCOPE, filters, _text),
        fetch=limit + 1,
    )
    return _page(rows, limit, CLUBS_SCOPE, filters, lambda row: (row.slug, row.id))


async def get_club(session: AsyncSession, club_id: uuid.UUID) -> Club:
    club = await repository.get_club(session, club_id)
    if club is None:
        raise NotFoundError("Club not found.")
    return club


class StageRulesetSource(StrEnum):
    """Where a stage's effective ruleset comes from."""

    SEASON = "season"
    STAGE = "stage"


@dataclass(frozen=True, slots=True)
class StageView:
    """A stage with its effective ruleset and its sorted distinct group codes."""

    stage: Stage
    ruleset: Ruleset
    ruleset_source: StageRulesetSource
    groups: Sequence[str]


async def list_season_stages(
    session: AsyncSession,
    season_id: uuid.UUID,
    *,
    stage_type: str | None,
    limit: int,
    cursor: str | None,
) -> Page[StageView]:
    """Stages of a season by ``(sequence, id)``; an unknown season is a 404, not ``[]``.

    The cursor is bound to the season id from the path, so it is validated before the
    season is loaded.

    One keyset query for the page plus one batched query for the group codes of its
    group stages (no per-stage query).
    """
    filters = {"season": str(season_id), "type": stage_type}
    after = _keys(cursor, STAGES_SCOPE, filters, _sequence)  # rejected before any query
    season = await get_season(session, season_id)
    rows = await repository.list_stages(
        session, season.id, stage_type=stage_type, after=after, fetch=limit + 1
    )
    page = _page(rows, limit, STAGES_SCOPE, filters, lambda row: (row.sequence, row.id))
    groups = await repository.group_codes_for_stages(session, [row.id for row in page.items])
    views = [
        StageView(
            stage=row,
            ruleset=row.ruleset_override or season.ruleset,
            ruleset_source=(
                StageRulesetSource.STAGE
                if row.ruleset_override is not None
                else StageRulesetSource.SEASON
            ),
            groups=groups.get(row.id, ()),
        )
        for row in page.items
    ]
    return Page(items=views, next_cursor=page.next_cursor)


async def list_stage_rounds(
    session: AsyncSession, stage_id: uuid.UUID, *, limit: int, cursor: str | None
) -> Page[Round]:
    """Rounds of a stage by ``(sequence, id)``; an unknown stage is a 404, not ``[]``."""
    filters = {"stage": str(stage_id)}
    after = _keys(cursor, ROUNDS_SCOPE, filters, _sequence)  # rejected before any query
    stage = await repository.get_stage(session, stage_id)
    if stage is None:
        raise NotFoundError("Stage not found.")
    rows = await repository.list_rounds(session, stage.id, after=after, fetch=limit + 1)
    return _page(rows, limit, ROUNDS_SCOPE, filters, lambda row: (row.sequence, row.id))
