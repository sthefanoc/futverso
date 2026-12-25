"""Provenance read services used by the public API (task 03.5b; read-only, never commit).

Only sources approved for display are listed; licence review fields never leave the
module. ``list_sources`` applies the keyset contract of ``futverso.core.pagination``
(ADR-016): it reads one row more than the page size and returns a cursor for the next
page only when that extra row exists.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from futverso.core.pagination import decode_cursor, encode_cursor, parse_uuid_key
from futverso.modules.provenance import repository
from futverso.modules.provenance.models import Source

SOURCES_SCOPE = "sources:slug-asc"


@dataclass(frozen=True, slots=True)
class SourcePage:
    items: Sequence[Source]
    next_cursor: str | None


async def list_sources(session: AsyncSession, *, limit: int, cursor: str | None) -> SourcePage:
    after: tuple[str, uuid.UUID] | None = None
    if cursor is not None:
        slug, row_id = decode_cursor(cursor, SOURCES_SCOPE, {}, arity=2)
        after = (slug, parse_uuid_key(row_id))
    rows = await repository.list_display_sources(session, after=after, fetch=limit + 1)
    items = rows[:limit]
    if len(rows) <= limit:
        return SourcePage(items, None)
    last = items[-1]
    return SourcePage(items, encode_cursor(SOURCES_SCOPE, {}, [last.slug, str(last.id)]))
