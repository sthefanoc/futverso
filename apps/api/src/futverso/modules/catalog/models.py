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
    global unique constraint. ``source_id`` arrives with the provenance task (02.4).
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
