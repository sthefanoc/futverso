"""Coverage tables (task 03.5b, ADR-026): edition certifications and their snapshots.

Both tables are append-only (guard triggers, SQLSTATE 23000): a certification is
withdrawn by a later ``revoke`` row, never by an update or a delete.
"""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    CHAR,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

import futverso.modules.catalog.models  # pyright: ignore[reportUnusedImport]
import futverso.modules.provenance.models  # noqa: F401  # pyright: ignore[reportUnusedImport]
from futverso.core.db import Base

HANDLE_PATTERN = r"^[a-z][a-z0-9._:-]{0,79}$"


class CertificationAction(StrEnum):
    CERTIFY = "certify"
    REVOKE = "revoke"


class SeasonCertification(Base):
    """One certification or revocation of a season's coverage, in order (``seq``).

    A ``certify`` row records the data version and the report checksum the actor saw; a
    ``revoke`` row withdraws the season's latest certification. Never updated or deleted.
    """

    __tablename__ = "season_certification"
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012 - SQLAlchemy reads a plain dict
    __table_args__ = (
        CheckConstraint("action IN ('certify', 'revoke')", name="action_valid"),
        CheckConstraint(
            "(action = 'certify') = (report_checksum IS NOT NULL)", name="checksum_iff_certify"
        ),
        CheckConstraint("report_checksum ~ '^[0-9a-f]{64}$'", name="report_checksum_format"),
        CheckConstraint("data_version >= 0", name="data_version_not_negative"),
        CheckConstraint("btrim(note) <> ''", name="note_not_blank"),
        CheckConstraint(f"actor ~ '{HANDLE_PATTERN}'", name="actor_format"),
        Index("ix_season_certification_season_id_seq", "season_id", "seq"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True))  # insertion order
    season_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("season.id", ondelete="RESTRICT"))
    action: Mapped[str] = mapped_column(String(8))
    data_version: Mapped[int] = mapped_column(BigInteger)
    report_checksum: Mapped[str | None] = mapped_column(CHAR(64))
    note: Mapped[str] = mapped_column(String(500))
    actor: Mapped[str] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SourceCoverage(Base):
    """What one source contributed to a season when it was certified. Never changed."""

    __tablename__ = "source_coverage"
    __table_args__ = (
        CheckConstraint("fixtures_observed >= 0", name="fixtures_not_negative"),
        CheckConstraint("scores_observed >= 0", name="scores_not_negative"),
        CheckConstraint("btrim(licence_status) <> ''", name="licence_status_not_blank"),
    )

    certification_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("season_certification.id", ondelete="RESTRICT"), primary_key=True
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("source.id", ondelete="RESTRICT"), primary_key=True, index=True
    )
    licence_status: Mapped[str] = mapped_column(String(16))
    fixtures_observed: Mapped[int] = mapped_column(Integer)
    scores_observed: Mapped[int] = mapped_column(Integer)
    last_published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
