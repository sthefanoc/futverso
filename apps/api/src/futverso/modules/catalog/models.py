"""Catalog ORM models (ADR-006, ADR-007).

Constraint and index names come from ``futverso.core.db.NAMING_CONVENTION``; check
constraints get ``ck_<table>_<name>``. Relationships are view-only and ``lazy="raise"``:
repositories load related rows explicitly, never through implicit async lazy loads.
"""

import uuid
from datetime import date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    CHAR,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    SmallInteger,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

# Registers the ``source`` table that ``club_alias.source_id`` references (ADR-018).
import futverso.modules.provenance.models  # noqa: F401  # pyright: ignore[reportUnusedImport]
from futverso.core.db import Base, TimestampMixin

SLUG_CHECK = r"slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'"
COUNTRY_CHECK = r"country_code ~ '^[A-Z]{2}$'"


class CompetitionCategory(StrEnum):
    LEAGUE = "league"
    CUP = "cup"
    SUPER_CUP = "super_cup"
    STATE_CHAMPIONSHIP = "state_championship"
    OTHER = "other"


class SeasonStatus(StrEnum):
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class StageType(StrEnum):
    LEAGUE = "league"
    GROUP = "group"
    KNOCKOUT = "knockout"
    PLAYOFF = "playoff"


class ParticipationStatus(StrEnum):
    ACTIVE = "active"
    WITHDRAWN = "withdrawn"
    EXCLUDED = "excluded"


def _in_list(column: str, values: type[StrEnum]) -> str:
    return f"{column} IN ({', '.join(repr(v.value) for v in values)})"


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(
        primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )


class Competition(TimestampMixin, Base):
    __tablename__ = "competition"
    __table_args__ = (
        UniqueConstraint("slug"),
        CheckConstraint(SLUG_CHECK, name="slug_format"),
        CheckConstraint("btrim(name) <> ''", name="name_not_blank"),
        CheckConstraint(COUNTRY_CHECK, name="country_code_format"),
        CheckConstraint("level >= 1", name="level_positive"),
        CheckConstraint(_in_list("category", CompetitionCategory), name="category_valid"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    slug: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(String(200))
    country_code: Mapped[str] = mapped_column(CHAR(2))
    level: Mapped[int | None] = mapped_column(SmallInteger)
    category: Mapped[str] = mapped_column(String(32))


class Ruleset(Base):
    """Immutable: a database trigger rejects every UPDATE and DELETE (ADR-007).

    No ``updated_at``: a row never changes. Corrections are new versions.
    """

    __tablename__ = "ruleset"
    __table_args__ = (
        UniqueConstraint("competition_id", "version"),
        # Target of the composite foreign key from ``season``.
        UniqueConstraint("id", "competition_id"),
        CheckConstraint(r"version ~ '^[a-z0-9]+([.-][a-z0-9]+)*$'", name="version_format"),
        CheckConstraint("jsonb_typeof(config) = 'object'", name="config_is_object"),
        CheckConstraint("regulation_uri ~ '^https://'", name="regulation_uri_https"),
        CheckConstraint("checksum ~ '^[0-9a-f]{64}$'", name="checksum_format"),
    )
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 - SQLAlchemy reads a plain dict

    id: Mapped[uuid.UUID] = _uuid_pk()
    competition_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("competition.id", ondelete="RESTRICT")
    )
    version: Mapped[str] = mapped_column(String(64))
    config: Mapped[dict[str, Any]] = mapped_column(JSONB)
    regulation_uri: Mapped[str] = mapped_column(String(2048))
    checksum: Mapped[str] = mapped_column(CHAR(64))
    effective_from: Mapped[date] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Season(TimestampMixin, Base):
    __tablename__ = "season"
    __table_args__ = (
        UniqueConstraint("competition_id", "label"),
        # Target of the composite foreign key from ``stage`` (same competition).
        UniqueConstraint("id", "competition_id"),
        # The ruleset must belong to the same competition.
        ForeignKeyConstraint(
            ["ruleset_id", "competition_id"],
            ["ruleset.id", "ruleset.competition_id"],
            name="fk_season_ruleset_id_competition_id_ruleset",
            ondelete="RESTRICT",
        ),
        CheckConstraint(r"label ~ '^[0-9A-Za-z][0-9A-Za-z./-]*$'", name="label_format"),
        CheckConstraint(
            "start_date IS NULL OR end_date IS NULL OR start_date <= end_date", name="date_range"
        ),
        CheckConstraint(_in_list("status", SeasonStatus), name="status_valid"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    competition_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("competition.id", ondelete="RESTRICT")
    )
    label: Mapped[str] = mapped_column(String(32))
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16))
    ruleset_id: Mapped[uuid.UUID] = mapped_column(index=True)

    competition: Mapped[Competition] = relationship(viewonly=True, lazy="raise")
    ruleset: Mapped[Ruleset] = relationship(
        primaryjoin="Season.ruleset_id == Ruleset.id",
        foreign_keys="Season.ruleset_id",
        viewonly=True,
        lazy="raise",
    )


class Club(TimestampMixin, Base):
    """``canonical_name`` is not unique: homonymous clubs are distinct rows."""

    __tablename__ = "club"
    __table_args__ = (
        UniqueConstraint("slug"),
        CheckConstraint(SLUG_CHECK, name="slug_format"),
        CheckConstraint("btrim(canonical_name) <> ''", name="canonical_name_not_blank"),
        CheckConstraint(COUNTRY_CHECK, name="country_code_format"),
        CheckConstraint(r"state_code ~ '^[A-Z0-9]{1,3}$'", name="state_code_format"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    slug: Mapped[str] = mapped_column(String(80))
    canonical_name: Mapped[str] = mapped_column(String(200))
    country_code: Mapped[str] = mapped_column(CHAR(2))
    state_code: Mapped[str | None] = mapped_column(String(3))
    founded_date: Mapped[date | None] = mapped_column(Date)
    active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))

    aliases: Mapped[list["ClubAlias"]] = relationship(
        viewonly=True,
        lazy="raise",
        order_by="(ClubAlias.valid_from.asc().nulls_first(), ClubAlias.name, ClubAlias.id)",
    )


class ClubAlias(TimestampMixin, Base):
    """A name a club is known by, optionally bounded by inclusive validity dates.

    The same alias may belong to several clubs, so ``normalized_name`` has an index but no
    global unique constraint. ``source_id`` names the source the alias was observed in.
    """

    __tablename__ = "club_alias"
    __table_args__ = (
        UniqueConstraint(
            "club_id", "normalized_name", "valid_from", postgresql_nulls_not_distinct=True
        ),
        CheckConstraint("btrim(name) <> ''", name="name_not_blank"),
        CheckConstraint("btrim(normalized_name) <> ''", name="normalized_name_not_blank"),
        CheckConstraint(
            "valid_from IS NULL OR valid_to IS NULL OR valid_from <= valid_to",
            name="validity_range",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    club_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("club.id", ondelete="RESTRICT"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    normalized_name: Mapped[str] = mapped_column(String(200), index=True)
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    source_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("source.id", ondelete="RESTRICT"), index=True
    )


# Competition structure (task 02.2a, ADR-017). The redundant ``season_id`` and
# ``competition_id`` columns exist so composite foreign keys can enforce "same season" and
# "same competition" in PostgreSQL itself. Composite foreign keys carry explicit names:
# the naming convention only spells the first column.


class Venue(TimestampMixin, Base):
    """A stadium or ground. ``name`` is not unique; the curated ``slug`` is the key."""

    __tablename__ = "venue"
    __table_args__ = (
        UniqueConstraint("slug"),
        CheckConstraint(SLUG_CHECK, name="slug_format"),
        CheckConstraint("btrim(name) <> ''", name="name_not_blank"),
        CheckConstraint("city IS NULL OR btrim(city) <> ''", name="city_not_blank"),
        CheckConstraint(r"state_code ~ '^[A-Z0-9]{1,3}$'", name="state_code_format"),
        CheckConstraint(COUNTRY_CHECK, name="country_code_format"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    slug: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(String(200))
    city: Mapped[str | None] = mapped_column(String(120))
    state_code: Mapped[str | None] = mapped_column(String(3))
    country_code: Mapped[str] = mapped_column(CHAR(2))


class Participation(TimestampMixin, Base):
    """A club registered in one season. Never deleted: a club that leaves changes status."""

    __tablename__ = "participation"
    __table_args__ = (
        UniqueConstraint("season_id", "club_id"),
        # Target of the composite foreign keys from ``stage_membership`` (and ``match``).
        UniqueConstraint("id", "season_id"),
        CheckConstraint(_in_list("status", ParticipationStatus), name="status_valid"),
        CheckConstraint("status <> 'active' OR left_on IS NULL", name="left_on_only_when_inactive"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    season_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("season.id", ondelete="RESTRICT"))
    club_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("club.id", ondelete="RESTRICT"), index=True
    )
    status: Mapped[str] = mapped_column(String(16), server_default=text("'active'"))
    left_on: Mapped[date | None] = mapped_column(Date)


class Stage(TimestampMixin, Base):
    """A phase of a season (league, group stage, knockout or playoff).

    ``ruleset_id`` NULL means the stage inherits the season's ruleset; a non-NULL
    override must belong to the same competition (composite foreign key, MATCH SIMPLE).
    """

    __tablename__ = "stage"
    __table_args__ = (
        UniqueConstraint("season_id", "slug"),
        UniqueConstraint("season_id", "sequence"),
        # Target of the composite foreign keys from ``stage_membership`` (and ``match``).
        UniqueConstraint("id", "season_id"),
        ForeignKeyConstraint(
            ["season_id", "competition_id"],
            ["season.id", "season.competition_id"],
            name="fk_stage_season_id_competition_id_season",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["ruleset_id", "competition_id"],
            ["ruleset.id", "ruleset.competition_id"],
            name="fk_stage_ruleset_id_competition_id_ruleset",
            ondelete="RESTRICT",
        ),
        CheckConstraint(SLUG_CHECK, name="slug_format"),
        CheckConstraint("btrim(name) <> ''", name="name_not_blank"),
        CheckConstraint(_in_list("type", StageType), name="type_valid"),
        CheckConstraint("sequence >= 1", name="sequence_positive"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    season_id: Mapped[uuid.UUID] = mapped_column()
    competition_id: Mapped[uuid.UUID] = mapped_column()
    slug: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(String(200))
    type: Mapped[str] = mapped_column(String(16))
    sequence: Mapped[int] = mapped_column(SmallInteger)
    ruleset_id: Mapped[uuid.UUID | None] = mapped_column(index=True)

    season: Mapped[Season] = relationship(
        primaryjoin="Stage.season_id == Season.id",
        foreign_keys="Stage.season_id",
        viewonly=True,
        lazy="raise",
    )
    ruleset_override: Mapped[Ruleset | None] = relationship(
        primaryjoin="Stage.ruleset_id == Ruleset.id",
        foreign_keys="Stage.ruleset_id",
        viewonly=True,
        lazy="raise",
    )


class StageMembership(TimestampMixin, Base):
    """A participation in a stage, optionally in a group (``group_code``).

    The stage and the participation must belong to the same season (two composite foreign
    keys through ``season_id``). ``group_code`` is required for group stages and forbidden
    otherwise; that rule is checked by the service (ADR-017).
    """

    __tablename__ = "stage_membership"
    __table_args__ = (
        UniqueConstraint("stage_id", "participation_id"),
        ForeignKeyConstraint(
            ["stage_id", "season_id"],
            ["stage.id", "stage.season_id"],
            name="fk_stage_membership_stage_id_season_id_stage",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["participation_id", "season_id"],
            ["participation.id", "participation.season_id"],
            name="fk_stage_membership_participation_id_season_id_participation",
            ondelete="RESTRICT",
        ),
        CheckConstraint(r"group_code ~ '^[A-Z0-9]{1,8}$'", name="group_code_format"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    stage_id: Mapped[uuid.UUID] = mapped_column()
    season_id: Mapped[uuid.UUID] = mapped_column()
    participation_id: Mapped[uuid.UUID] = mapped_column(index=True)
    group_code: Mapped[str | None] = mapped_column(String(8))


class Round(TimestampMixin, Base):
    """An ordered round of a stage. ``sequence`` orders; ``number`` is the official number.

    A two-legged knockout tie is one round; its legs are matches (02.3).
    """

    __tablename__ = "round"
    __table_args__ = (
        UniqueConstraint("stage_id", "sequence"),
        # NULLs are distinct: several unnumbered rounds are allowed.
        UniqueConstraint("stage_id", "number"),
        # Target of the composite foreign key from ``match`` (02.3).
        UniqueConstraint("id", "stage_id"),
        CheckConstraint("sequence >= 1", name="sequence_positive"),
        CheckConstraint("number >= 1", name="number_positive"),
        CheckConstraint("btrim(label) <> ''", name="label_not_blank"),
        CheckConstraint(
            "start_date IS NULL OR end_date IS NULL OR start_date <= end_date", name="date_range"
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    stage_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stage.id", ondelete="RESTRICT"))
    sequence: Mapped[int] = mapped_column(SmallInteger)
    number: Mapped[int | None] = mapped_column(SmallInteger)
    label: Mapped[str] = mapped_column(String(80))
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
