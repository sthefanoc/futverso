"""Match ORM models (ADR-008).

``dataset_release`` and ``match_revision`` are append-only: database triggers reject every
UPDATE and DELETE. ``match`` holds the match identity (immutable, guarded by a trigger)
and the current projection: a pointer to its latest revision plus copies of the columns
the list endpoint sorts and filters on, verified at COMMIT by deferred constraint triggers.
"""

import uuid
from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    SmallInteger,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

# Registers the catalog tables (stage, round, stage_membership, venue) that the foreign
# keys below reference by name. Nothing else from the catalog's internals is used here.
import futverso.modules.catalog.models  # pyright: ignore[reportUnusedImport]

# Registers ``source_record``, referenced by ``match_revision.source_record_id`` (ADR-018).
import futverso.modules.provenance.models  # noqa: F401  # pyright: ignore[reportUnusedImport]
from futverso.core.db import Base, TimestampMixin


class MatchStatus(StrEnum):
    SCHEDULED = "scheduled"
    LIVE = "live"
    SUSPENDED = "suspended"
    POSTPONED = "postponed"
    CANCELLED = "cancelled"
    FINISHED = "finished"
    AWARDED = "awarded"
    ABANDONED = "abandoned"


class TimePrecision(StrEnum):
    EXACT = "exact"
    DATE_ONLY = "date_only"
    UNKNOWN = "unknown"


class ReleaseCause(StrEnum):
    INGESTION = "ingestion"
    CORRECTION = "correction"
    MANUAL = "manual"
    SEED = "seed"


def _in_list(column: str, values: type[StrEnum]) -> str:
    return f"{column} IN ({', '.join(repr(v.value) for v in values)})"


# Sort sentinels for unknown kickoffs: unknown dates sort last, and date-only kickoffs
# sort after the timed kickoffs of the same day. The plausibility CHECKs on revisions
# keep real values far from them. Written exactly as PostgreSQL deparses them, so the
# migration autogenerate comparison sees no drift (and the timestamp does not depend on
# the session time zone).
SORT_ON_SQL = "COALESCE(local_date, '9999-12-31'::date)"
SORT_AT_SQL = (
    "COALESCE(scheduled_at, "
    "timezone('UTC'::text, '9999-12-31 23:59:59.999999'::timestamp without time zone))"
)
_NOT_BLANK_NOTE = "note IS NULL OR btrim(note) <> ''"


class DatasetRelease(Base):
    """One publication: a gapless, commit-ordered ``version`` (allocated by the service)."""

    __tablename__ = "dataset_release"
    __table_args__ = (
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint(_in_list("cause", ReleaseCause), name="cause_valid"),
        CheckConstraint(r"created_by ~ '^[a-z][a-z0-9._:-]{0,79}$'", name="created_by_format"),
        CheckConstraint(_NOT_BLANK_NOTE, name="note_not_blank"),
    )
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 - SQLAlchemy reads a plain dict

    version: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    cause: Mapped[str] = mapped_column(String(16))
    created_by: Mapped[str] = mapped_column(String(80))
    note: Mapped[str | None] = mapped_column(String(500))
    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Match(TimestampMixin, Base):
    """A fixture between two members of a stage. Identity columns never change."""

    __tablename__ = "match"
    __table_args__ = (
        ForeignKeyConstraint(
            ["stage_id", "season_id"],
            ["stage.id", "stage.season_id"],
            name="fk_match_stage_id_season_id_stage",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["round_id", "stage_id"],
            ["round.id", "round.stage_id"],
            name="fk_match_round_id_stage_id_round",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["stage_id", "home_participation_id"],
            ["stage_membership.stage_id", "stage_membership.participation_id"],
            name="fk_match_stage_id_home_participation_id_stage_membership",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["stage_id", "away_participation_id"],
            ["stage_membership.stage_id", "stage_membership.participation_id"],
            name="fk_match_stage_id_away_participation_id_stage_membership",
            ondelete="RESTRICT",
        ),
        # The projection pointer: only a revision of this same match, checked at COMMIT
        # (the first revision is inserted after its match). ``use_alter`` breaks the cycle.
        ForeignKeyConstraint(
            ["current_revision_id", "id"],
            ["match_revision.id", "match_revision.match_id"],
            name="fk_match_current_revision_id_id_match_revision",
            ondelete="RESTRICT",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        UniqueConstraint("stage_id", "slot"),
        CheckConstraint(
            "home_participation_id <> away_participation_id", name="distinct_participants"
        ),
        CheckConstraint("leg >= 1", name="leg_positive"),
        CheckConstraint(r"slot ~ '^[a-z0-9]+(-[a-z0-9]+)*$'", name="slot_format"),
        CheckConstraint("current_version >= 1", name="current_version_positive"),
        CheckConstraint(_in_list("status", MatchStatus), name="status_valid"),
        CheckConstraint(_in_list("time_precision", TimePrecision), name="time_precision_valid"),
        # Explicit names: ``column_0_N_label`` would repeat the table name per column.
        Index("ix_match_stage_id_round_id", "stage_id", "round_id"),
        Index("ix_match_sort_on_sort_at_id", "sort_on", "sort_at", "id"),
        Index("ix_match_season_id_sort_on_sort_at_id", "season_id", "sort_on", "sort_at", "id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    season_id: Mapped[uuid.UUID] = mapped_column()
    stage_id: Mapped[uuid.UUID] = mapped_column()
    round_id: Mapped[uuid.UUID | None] = mapped_column()
    home_participation_id: Mapped[uuid.UUID] = mapped_column(index=True)
    away_participation_id: Mapped[uuid.UUID] = mapped_column(index=True)
    leg: Mapped[int | None] = mapped_column(SmallInteger)
    slot: Mapped[str | None] = mapped_column(String(40))
    current_revision_id: Mapped[uuid.UUID] = mapped_column()
    current_version: Mapped[int] = mapped_column(Integer)
    # Projection copies of the current revision.
    status: Mapped[str] = mapped_column(String(16))
    time_precision: Mapped[str] = mapped_column(String(16))
    local_date: Mapped[date | None] = mapped_column(Date)
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sort_on: Mapped[date] = mapped_column(Date, Computed(SORT_ON_SQL, persisted=True))
    sort_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), Computed(SORT_AT_SQL, persisted=True)
    )


_SCORES = (
    "home_goals",
    "away_goals",
    "home_extra_time_goals",
    "away_extra_time_goals",
    "home_penalties",
    "away_penalties",
)


class MatchRevision(Base):
    """One observed state of a match. Never updated or deleted (ADR-008).

    ``home_goals``/``away_goals`` are regular time (stoppage included); the extra-time
    columns hold only the goals scored in extra time; penalties are the shoot-out and
    never count as goals.
    """

    __tablename__ = "match_revision"
    __table_args__ = (
        # Target of the projection pointer on ``match``.
        UniqueConstraint("id", "match_id"),
        UniqueConstraint("match_id", "version"),
        # One revision per match per release; also serves (match_id, dataset_version DESC).
        UniqueConstraint("match_id", "dataset_version"),
        # Most revisions predate provenance or are manual: index only the linked ones.
        Index(
            "ix_match_revision_source_record_id",
            "source_record_id",
            postgresql_where=text("source_record_id IS NOT NULL"),
        ),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint(_in_list("status", MatchStatus), name="status_valid"),
        CheckConstraint(_in_list("time_precision", TimePrecision), name="time_precision_valid"),
        CheckConstraint(
            "(time_precision = 'exact' AND scheduled_at IS NOT NULL AND local_date IS NOT NULL)"
            " OR (time_precision = 'date_only' AND scheduled_at IS NULL"
            " AND local_date IS NOT NULL)"
            " OR (time_precision = 'unknown' AND scheduled_at IS NULL AND local_date IS NULL)",
            name="kickoff_matches_precision",
        ),
        CheckConstraint(
            "local_date BETWEEN '1850-01-01' AND '2199-12-31'", name="local_date_plausible"
        ),
        CheckConstraint(
            "scheduled_at BETWEEN '1850-01-01 00:00:00+00' AND '2199-12-31 23:59:59+00'",
            name="scheduled_at_plausible",
        ),
        CheckConstraint("(home_goals IS NULL) = (away_goals IS NULL)", name="regular_goals_paired"),
        CheckConstraint(
            "(home_extra_time_goals IS NULL) = (away_extra_time_goals IS NULL)",
            name="extra_time_goals_paired",
        ),
        CheckConstraint(
            "(home_penalties IS NULL) = (away_penalties IS NULL)", name="penalties_paired"
        ),
        CheckConstraint(
            " AND ".join(f"{column} >= 0" for column in _SCORES), name="goals_non_negative"
        ),
        CheckConstraint(
            "home_extra_time_goals IS NULL OR home_goals IS NOT NULL",
            name="extra_time_requires_regular",
        ),
        CheckConstraint(
            "home_penalties IS NULL OR home_goals IS NOT NULL", name="penalties_require_regular"
        ),
        CheckConstraint(
            "status NOT IN ('scheduled', 'postponed', 'cancelled') OR ("
            + " AND ".join(f"{column} IS NULL" for column in _SCORES)
            + ")",
            name="no_score_before_play",
        ),
        CheckConstraint(
            "status <> 'finished' OR home_goals IS NOT NULL", name="finished_has_goals"
        ),
        CheckConstraint(
            "status <> 'finished' OR home_penalties IS NULL OR home_penalties <> away_penalties",
            name="finished_shootout_has_winner",
        ),
        CheckConstraint(
            "NOT counted OR (status IN ('finished', 'awarded') AND home_goals IS NOT NULL)",
            name="counted_only_for_results",
        ),
        CheckConstraint("checksum ~ '^[0-9a-f]{64}$'", name="checksum_format"),
        CheckConstraint(_NOT_BLANK_NOTE, name="note_not_blank"),
    )
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 - SQLAlchemy reads a plain dict

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    match_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("match.id", ondelete="RESTRICT"))
    version: Mapped[int] = mapped_column(Integer)
    dataset_version: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("dataset_release.version", ondelete="RESTRICT"), index=True
    )
    status: Mapped[str] = mapped_column(String(16))
    time_precision: Mapped[str] = mapped_column(String(16))
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    local_date: Mapped[date | None] = mapped_column(Date)
    venue_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("venue.id", ondelete="RESTRICT"))
    neutral_venue: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    home_goals: Mapped[int | None] = mapped_column(SmallInteger)
    away_goals: Mapped[int | None] = mapped_column(SmallInteger)
    home_extra_time_goals: Mapped[int | None] = mapped_column(SmallInteger)
    away_extra_time_goals: Mapped[int | None] = mapped_column(SmallInteger)
    home_penalties: Mapped[int | None] = mapped_column(SmallInteger)
    away_penalties: Mapped[int | None] = mapped_column(SmallInteger)
    counted: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    checksum: Mapped[str] = mapped_column(CHAR(64))
    note: Mapped[str | None] = mapped_column(String(500))
    # The observation this revision was published from; not part of ``checksum``.
    source_record_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("source_record.id", ondelete="RESTRICT")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
