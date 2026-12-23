"""Match read services used by the public API (read-only, never commit).

``list_matches`` applies the keyset contract of ``futverso.core.pagination`` (ADR-016)
over the null-safe kickoff sort ``(sort_on, sort_at, id)`` (ADR-008). The page and
``meta.dataset_version`` are read from one ``REPEATABLE READ`` snapshot, so the version
reported is exactly the one the items reflect.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from futverso.core.errors import NotFoundError
from futverso.core.pagination import (
    date_key,
    decode_cursor,
    encode_cursor,
    parse_date_key,
    parse_timestamp_key,
    parse_uuid_key,
    timestamp_key,
)
from futverso.modules.catalog import public
from futverso.modules.matches import repository
from futverso.modules.matches.models import Match, MatchRevision
from futverso.modules.matches.repository import MatchFilters

MATCHES_SCOPE = "matches:kickoff-asc"


@dataclass(frozen=True, slots=True)
class MatchView:
    """A match with its current revision, its release time and both clubs."""

    match: Match
    revision: MatchRevision
    published_at: datetime
    home_club_id: uuid.UUID
    away_club_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class MatchPage:
    items: Sequence[MatchView]
    next_cursor: str | None
    dataset_version: int | None


@dataclass(frozen=True, slots=True)
class MatchQuery:
    season_id: uuid.UUID | None = None
    stage_id: uuid.UUID | None = None
    round_id: uuid.UUID | None = None
    club_id: uuid.UUID | None = None
    status: str | None = None
    date_from: date | None = None
    date_to: date | None = None

    def fingerprint(self) -> dict[str, str | None]:
        """Every filter, so a cursor replayed with other filters is rejected."""

        def text(value: object) -> str | None:
            return None if value is None else str(value)

        return {
            "season_id": text(self.season_id),
            "stage_id": text(self.stage_id),
            "round_id": text(self.round_id),
            "club_id": text(self.club_id),
            "status": self.status,
            "from": text(self.date_from),
            "to": text(self.date_to),
        }


def _after(cursor: str | None, query: MatchQuery) -> tuple[date, datetime, uuid.UUID] | None:
    if cursor is None:
        return None
    on, at, row_id = decode_cursor(cursor, MATCHES_SCOPE, query.fingerprint(), arity=3)
    return parse_date_key(on), parse_timestamp_key(at), parse_uuid_key(row_id)


async def _snapshot(session: AsyncSession) -> None:
    """Start the request's transaction at REPEATABLE READ (one snapshot for the page).

    Must run before the session's first statement; the pool restores the default level
    when the connection is returned.
    """
    await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})


async def _views(session: AsyncSession, rows: Sequence[repository.MatchRow]) -> list[MatchView]:
    participations = {
        participation_id
        for row in rows
        for participation_id in (row[0].home_participation_id, row[0].away_participation_id)
    }
    clubs = await public.club_ids_for_participations(session, sorted(participations))
    return [
        MatchView(
            match=match,
            revision=revision,
            published_at=published_at,
            home_club_id=clubs[match.home_participation_id],
            away_club_id=clubs[match.away_participation_id],
        )
        for match, revision, published_at in rows
    ]


async def list_matches(
    session: AsyncSession, query: MatchQuery, *, limit: int, cursor: str | None
) -> MatchPage:
    """Current matches in kickoff order. Unknown filter ids give an empty page, not 404.

    One keyset query plus one batched club lookup per page. The cursor is validated before
    any query.
    """
    after = _after(cursor, query)
    await _snapshot(session)
    dataset_version = await repository.latest_dataset_version(session)
    participation_ids = (
        None
        if query.club_id is None
        else await public.participation_ids_for_club(session, query.club_id)
    )
    if participation_ids == []:
        return MatchPage(items=[], next_cursor=None, dataset_version=dataset_version)
    filters = MatchFilters(
        season_id=query.season_id,
        stage_id=query.stage_id,
        round_id=query.round_id,
        participation_ids=participation_ids,
        status=query.status,
        date_from=query.date_from,
        date_to=query.date_to,
    )
    rows = await repository.list_matches(session, filters, after=after, fetch=limit + 1)
    items = await _views(session, rows[:limit])
    next_cursor = None
    if len(rows) > limit:
        last = items[-1].match
        next_cursor = encode_cursor(
            MATCHES_SCOPE,
            query.fingerprint(),
            [date_key(last.sort_on), timestamp_key(last.sort_at), str(last.id)],
        )
    return MatchPage(items=items, next_cursor=next_cursor, dataset_version=dataset_version)


async def get_match(session: AsyncSession, match_id: uuid.UUID) -> MatchView:
    row = await repository.get_current_match(session, match_id)
    if row is None:
        raise NotFoundError("Match not found.")
    return (await _views(session, [row]))[0]
