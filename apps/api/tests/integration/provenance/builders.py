"""Fictional provenance builders (02.4a). Every URL uses the reserved .example domain."""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from futverso.modules.provenance import service
from futverso.modules.provenance.models import Source, SourceKind, SourceRecord
from futverso.modules.provenance.service import SourceUses

ACQUIRED = datetime(2031, 8, 9, 2, 0, tzinfo=UTC)
NOW = datetime(2031, 8, 9, 3, 0, tzinfo=UTC)
PUBLISHABLE = SourceUses(storage=True, display=True)
PAYLOAD: dict[str, Any] = {"mandante": "A", "visitante": "B", "gols": [1, 0]}


async def synthetic_source(
    session: AsyncSession, slug: str = "fonte-ficticia", uses: SourceUses | None = PUBLISHABLE
) -> Source:
    """An approved synthetic source (``uses=None`` leaves it pending)."""
    return await service.register_source(
        session,
        slug=slug,
        name="Fonte fictícia",
        kind=SourceKind.DATASET,
        homepage_url="https://dados.example/",
        terms_url="https://dados.example/termos",
        is_synthetic=True,
        synthetic_uses=uses,
    )


async def observe(
    session: AsyncSession,
    source_id: uuid.UUID,
    external_id: str = "partida-1",
    payload: dict[str, Any] | None = PAYLOAD,
    **kwargs: Any,
) -> SourceRecord:
    return await service.record_observation(
        session,
        source_id=source_id,
        record_type="match",
        external_id=external_id,
        acquired_at=kwargs.pop("acquired_at", ACQUIRED),
        payload=payload,
        now=NOW,
        **kwargs,
    )
