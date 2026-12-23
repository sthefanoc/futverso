"""Read facade of the matches module for other modules (architecture §3)."""

import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.matches.models import Match


async def existing_match_ids(session: AsyncSession, ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
    """The ids among ``ids`` that are matches."""
    if not ids:
        return set()
    return set(await session.scalars(select(Match.id).where(Match.id.in_(set(ids)))))
