"""Provenance API DTOs (task 03.5b, ADR-003): separate from the ORM models, read-only.

A source shows its identity and attribution only: its licence review (terms, reviewer,
note, permissions, retention) is internal and never exposed.
"""

import uuid
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from futverso.core.pagination import DEFAULT_LIMIT, Cursor, Limit, ListMeta
from futverso.modules.provenance.models import Source as SourceRow
from futverso.modules.provenance.models import SourceKind
from futverso.modules.provenance.queries import SourcePage


class SourceQuery(BaseModel):
    """Query parameters: unknown names are rejected (422), never ignored."""

    model_config = ConfigDict(extra="forbid")

    limit: Limit = DEFAULT_LIMIT
    cursor: Cursor = None


class Source(BaseModel):
    id: uuid.UUID
    slug: Annotated[str, Field(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")]
    name: str
    kind: SourceKind
    homepage_url: str | None
    attribution: str | None = Field(description="Credit to show next to the source's data.")
    is_synthetic: bool = Field(description="Fictional data made for development and tests.")

    @classmethod
    def build(cls, row: SourceRow) -> "Source":
        return cls(
            id=row.id,
            slug=row.slug,
            name=row.name,
            kind=SourceKind(row.kind),
            homepage_url=row.homepage_url,
            attribution=row.attribution,
            is_synthetic=row.is_synthetic,
        )


class SourceList(BaseModel):
    items: list[Source]
    next_cursor: str | None
    meta: ListMeta

    @classmethod
    def build(cls, page: SourcePage, limit: int) -> "SourceList":
        return cls(
            items=[Source.build(row) for row in page.items],
            next_cursor=page.next_cursor,
            meta=ListMeta(limit=limit),
        )
