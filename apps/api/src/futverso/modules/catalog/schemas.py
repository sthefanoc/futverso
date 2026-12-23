"""Catalog API DTOs (ADR-003): separate from the ORM models, read-only.

Timestamps and ``club_alias.normalized_name`` are internal and never exposed. Concrete
list classes (not a generic ``Page[T]``) keep the OpenAPI schema names stable.
"""

import uuid
from datetime import date
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from futverso.core.pagination import DEFAULT_LIMIT, Cursor, Limit, ListMeta
from futverso.modules.catalog import models
from futverso.modules.catalog.models import CompetitionCategory, SeasonStatus, StageType
from futverso.modules.catalog.queries import Page, StageRulesetSource, StageView
from futverso.modules.catalog.rules import SLUG_PATTERN, RulesetConfigV1

CountryCode = Annotated[str, Field(pattern=r"^[A-Z]{2}$", description="ISO 3166-1 alpha-2.")]
StateCode = Annotated[str, Field(pattern=r"^[A-Z0-9]{1,3}$")]


class _Query(BaseModel):
    """Query parameters: unknown names are rejected (422), never ignored."""

    model_config = ConfigDict(extra="forbid")


class CompetitionQuery(_Query):
    country_code: CountryCode | None = None
    category: CompetitionCategory | None = None
    limit: Limit = DEFAULT_LIMIT
    cursor: Cursor = None


class SeasonQuery(_Query):
    status: SeasonStatus | None = None
    limit: Limit = DEFAULT_LIMIT
    cursor: Cursor = None


class ClubQuery(_Query):
    country_code: CountryCode | None = None
    state_code: StateCode | None = None
    active: bool | None = None
    limit: Limit = DEFAULT_LIMIT
    cursor: Cursor = None


class StageQuery(_Query):
    type: StageType | None = None
    limit: Limit = DEFAULT_LIMIT
    cursor: Cursor = None


class RoundQuery(_Query):
    limit: Limit = DEFAULT_LIMIT
    cursor: Cursor = None


class Competition(BaseModel):
    id: uuid.UUID
    slug: Annotated[str, Field(pattern=SLUG_PATTERN)]
    name: str
    country_code: str
    level: int | None
    category: CompetitionCategory

    @classmethod
    def build(cls, row: models.Competition) -> "Competition":
        return cls(
            id=row.id,
            slug=row.slug,
            name=row.name,
            country_code=row.country_code,
            level=row.level,
            category=CompetitionCategory(row.category),
        )


class CompetitionList(BaseModel):
    items: list[Competition]
    next_cursor: str | None
    meta: ListMeta

    @classmethod
    def build(cls, page: Page[models.Competition], limit: int) -> "CompetitionList":
        return cls(
            items=[Competition.build(row) for row in page.items],
            next_cursor=page.next_cursor,
            meta=ListMeta(limit=limit),
        )


class RulesetRef(BaseModel):
    id: uuid.UUID
    version: str


class Season(BaseModel):
    id: uuid.UUID
    competition_id: uuid.UUID
    label: str
    start_date: date | None
    end_date: date | None
    status: SeasonStatus
    ruleset: RulesetRef

    @classmethod
    def build(cls, row: models.Season) -> "Season":
        return cls(
            id=row.id,
            competition_id=row.competition_id,
            label=row.label,
            start_date=row.start_date,
            end_date=row.end_date,
            status=SeasonStatus(row.status),
            ruleset=RulesetRef(id=row.ruleset.id, version=row.ruleset.version),
        )


class SeasonList(BaseModel):
    items: list[Season]
    next_cursor: str | None
    meta: ListMeta

    @classmethod
    def build(cls, page: Page[models.Season], limit: int) -> "SeasonList":
        return cls(
            items=[Season.build(row) for row in page.items],
            next_cursor=page.next_cursor,
            meta=ListMeta(limit=limit),
        )


class CompetitionRef(BaseModel):
    id: uuid.UUID
    slug: str
    name: str


class RulesetDetail(BaseModel):
    id: uuid.UUID
    version: str
    regulation_uri: str
    effective_from: date
    checksum: Annotated[str, Field(description="SHA-256 of the canonical config (ADR-007).")]
    config: RulesetConfigV1


class SeasonDetail(BaseModel):
    id: uuid.UUID
    label: str
    start_date: date | None
    end_date: date | None
    status: SeasonStatus
    competition: CompetitionRef
    ruleset: RulesetDetail

    @classmethod
    def build(cls, row: models.Season) -> "SeasonDetail":
        ruleset = row.ruleset
        return cls(
            id=row.id,
            label=row.label,
            start_date=row.start_date,
            end_date=row.end_date,
            status=SeasonStatus(row.status),
            competition=CompetitionRef(
                id=row.competition.id, slug=row.competition.slug, name=row.competition.name
            ),
            ruleset=RulesetDetail(
                id=ruleset.id,
                version=ruleset.version,
                regulation_uri=ruleset.regulation_uri,
                effective_from=ruleset.effective_from,
                checksum=ruleset.checksum,
                config=RulesetConfigV1.model_validate(ruleset.config),
            ),
        )


class Club(BaseModel):
    id: uuid.UUID
    slug: str
    canonical_name: str
    country_code: str
    state_code: str | None
    founded_date: date | None
    active: bool

    @classmethod
    def build(cls, row: models.Club) -> "Club":
        return cls(
            id=row.id,
            slug=row.slug,
            canonical_name=row.canonical_name,
            country_code=row.country_code,
            state_code=row.state_code,
            founded_date=row.founded_date,
            active=row.active,
        )


class ClubList(BaseModel):
    items: list[Club]
    next_cursor: str | None
    meta: ListMeta

    @classmethod
    def build(cls, page: Page[models.Club], limit: int) -> "ClubList":
        return cls(
            items=[Club.build(row) for row in page.items],
            next_cursor=page.next_cursor,
            meta=ListMeta(limit=limit),
        )


class ClubAlias(BaseModel):
    name: str
    valid_from: date | None
    valid_to: date | None

    @classmethod
    def build(cls, row: models.ClubAlias) -> "ClubAlias":
        return cls(name=row.name, valid_from=row.valid_from, valid_to=row.valid_to)


class ClubDetail(Club):
    aliases: list[ClubAlias] = Field(
        description="Ordered by valid_from (open start first), name, id."
    )

    @classmethod
    def build(cls, row: models.Club) -> "ClubDetail":
        base = Club.build(row).model_dump()
        return cls(**base, aliases=[ClubAlias.build(alias) for alias in row.aliases])


class Stage(BaseModel):
    id: uuid.UUID
    season_id: uuid.UUID
    slug: str
    name: str
    type: StageType
    sequence: int
    ruleset: RulesetRef = Field(description="The effective ruleset of the stage.")
    ruleset_source: StageRulesetSource = Field(
        description="`stage` for a stage override, `season` when inherited from the season."
    )
    groups: list[str] = Field(
        description="Sorted distinct group codes of the members; empty unless type is `group`."
    )

    @classmethod
    def build(cls, view: StageView) -> "Stage":
        row = view.stage
        return cls(
            id=row.id,
            season_id=row.season_id,
            slug=row.slug,
            name=row.name,
            type=StageType(row.type),
            sequence=row.sequence,
            ruleset=RulesetRef(id=view.ruleset.id, version=view.ruleset.version),
            ruleset_source=view.ruleset_source,
            groups=list(view.groups),
        )


class StageList(BaseModel):
    items: list[Stage]
    next_cursor: str | None
    meta: ListMeta

    @classmethod
    def build(cls, page: Page[StageView], limit: int) -> "StageList":
        return cls(
            items=[Stage.build(view) for view in page.items],
            next_cursor=page.next_cursor,
            meta=ListMeta(limit=limit),
        )


class Round(BaseModel):
    id: uuid.UUID
    stage_id: uuid.UUID
    sequence: int = Field(description="Order of the round within its stage.")
    number: int | None = Field(description="Official round number, when the round has one.")
    label: str
    start_date: date | None
    end_date: date | None

    @classmethod
    def build(cls, row: models.Round) -> "Round":
        return cls(
            id=row.id,
            stage_id=row.stage_id,
            sequence=row.sequence,
            number=row.number,
            label=row.label,
            start_date=row.start_date,
            end_date=row.end_date,
        )


class RoundList(BaseModel):
    items: list[Round]
    next_cursor: str | None
    meta: ListMeta

    @classmethod
    def build(cls, page: Page[models.Round], limit: int) -> "RoundList":
        return cls(
            items=[Round.build(row) for row in page.items],
            next_cursor=page.next_cursor,
            meta=ListMeta(limit=limit),
        )
