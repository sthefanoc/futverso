"""Ingestion ORM models (ADR-022): runs, staged records and issues.

``ingestion_run`` is mutable within a guarded lifecycle (counters never decrease);
``staging_record`` is immutable except for its validation state, once its published
version and once the purge of its payload (ADR-030); ``ingestion_issue`` is
immutable except for its one-time resolution; ``staging_reconciliation`` holds the latest
reconciliation verdict of a staged record (ADR-023) and is never deleted. Database
triggers enforce all four.
Imports ``provenance.models`` only to register the tables its foreign keys reference.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    CHAR,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

# Importing matches.models (which imports catalog.models) and provenance.models registers
# the tables the foreign keys reference.
import futverso.modules.matches.models  # noqa: F401  # pyright: ignore[reportUnusedImport]
from futverso.core.db import Base, TimestampMixin
from futverso.modules.provenance.models import HANDLE_PATTERN


class RunStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class ValidationState(StrEnum):
    STAGED = "staged"
    BLOCKED = "blocked"
    QUARANTINED = "quarantined"  # reconciled with a problem (ADR-023)
    RECONCILED = "reconciled"  # ready for publication (ADR-024)
    PUBLISHED = "published"  # published at ``published_version``; final (ADR-024)


class ReconcileOutcome(StrEnum):
    NEW = "new"
    CHANGED = "changed"
    UNCHANGED = "unchanged"
    CONFLICT = "conflict"
    UNRESOLVED = "unresolved"
    HELD = "held"


class RecordType(StrEnum):
    MATCH = "match"


class IssueSeverity(StrEnum):
    ERROR = "error"
    WARNING = "warning"


class IssueResolution(StrEnum):
    OPEN = "open"
    RESOLVED = "resolved"
    IGNORED = "ignored"


COUNTERS = ("records_seen", "records_staged", "records_unchanged", "records_rejected")
MAX_NORMALIZED_BYTES = 131_072
MAX_DETAILS_BYTES = 8192
_CODE = r"^[A-Z][A-Z0-9_]{0,39}$"
_EXTERNAL_ID = "{0} <> '' AND btrim({0}) = {0} AND {0} !~ '[[:cntrl:]]'"


def _in_list(column: str, values: type[StrEnum]) -> str:
    return f"{column} IN ({', '.join(repr(v.value) for v in values)})"


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(
        primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )


class IngestionRun(TimestampMixin, Base):
    """One run of one provider over one scope; resumable from its committed cursor."""

    __tablename__ = "ingestion_run"
    __table_args__ = (
        UniqueConstraint("id", "source_id"),  # target of the staging composite key
        Index(
            "uq_ingestion_run_source_id_scope_running",
            "source_id",
            "scope",
            unique=True,
            postgresql_where=text("status = 'running'"),
        ),
        Index("ix_ingestion_run_source_id_started_at", "source_id", "started_at"),
        CheckConstraint(
            r"scope ~ '^[a-z][a-z0-9_]*:[A-Za-z0-9][A-Za-z0-9._:/-]{0,110}$'", name="scope_format"
        ),
        CheckConstraint(_in_list("status", RunStatus), name="status_valid"),
        # A cursor is opaque but never carries a URL or a credential.
        CheckConstraint(
            "cursor !~ '[[:cntrl:][:space:]@]' AND cursor !~ '://'", name="cursor_format"
        ),
        *(CheckConstraint(f"{c} >= 0", name=f"{c}_non_negative") for c in COUNTERS),
        CheckConstraint("pages_done >= 0", name="pages_done_non_negative"),
        CheckConstraint(
            "records_seen = records_staged + records_unchanged + records_rejected",
            name="counts_add_up",
        ),
        CheckConstraint(f"error_code ~ '{_CODE}'", name="error_code_format"),
        CheckConstraint("(status = 'failed') = (error_code IS NOT NULL)", name="error_iff_failed"),
        CheckConstraint(f"created_by ~ '{HANDLE_PATTERN}'", name="created_by_format"),
        CheckConstraint("(status = 'running') = (ended_at IS NULL)", name="ended_iff_finished"),
        CheckConstraint("ended_at >= started_at", name="ended_after_started"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source.id", ondelete="RESTRICT"))
    scope: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(16), server_default=text("'running'"))
    cursor: Mapped[str | None] = mapped_column(String(500))
    pages_done: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    records_seen: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    records_staged: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    records_unchanged: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    records_rejected: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    error_code: Mapped[str | None] = mapped_column(String(40))
    created_by: Mapped[str] = mapped_column(String(80))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class StagingRecord(Base):
    """A normalised record of a run, with the checksum reimports compare against."""

    __tablename__ = "staging_record"
    __table_args__ = (
        ForeignKeyConstraint(
            ["run_id", "source_id"],
            ["ingestion_run.id", "ingestion_run.source_id"],
            name="fk_staging_record_run_source_ingestion_run",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["source_record_id", "source_id"],
            ["source_record.id", "source_record.source_id"],
            name="fk_staging_record_record_source_source_record",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("run_id", "record_type", "external_id"),
        UniqueConstraint("id", "run_id"),  # target of the issue composite key
        Index(
            "ix_staging_record_latest",
            "source_id",
            "record_type",
            "external_id",
            text("staged_seq DESC"),
        ),
        CheckConstraint(_in_list("record_type", RecordType), name="record_type_valid"),
        CheckConstraint(_EXTERNAL_ID.format("external_id"), name="external_id_format"),
        CheckConstraint("checksum ~ '^[0-9a-f]{64}$'", name="checksum_format"),
        CheckConstraint("jsonb_typeof(normalized_payload) = 'object'", name="payload_is_object"),
        CheckConstraint(
            f"octet_length(normalized_payload::text) <= {MAX_NORMALIZED_BYTES}",
            name="payload_size",
        ),
        CheckConstraint(_in_list("validation_state", ValidationState), name="state_valid"),
        CheckConstraint(
            "(validation_state = 'published') = (published_version IS NOT NULL)",
            name="published_iff_version",
        ),
        CheckConstraint(
            "normalized_payload_purged_at IS NULL OR normalized_payload IS NULL",
            name="purged_has_no_payload",
        ),
        CheckConstraint(
            "normalized_payload IS NOT NULL OR normalized_payload_purged_at IS NOT NULL",
            name="payload_or_purged",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    # Deterministic "latest staged" order (UUIDv4 ids are not ordered).
    staged_seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True))
    run_id: Mapped[uuid.UUID]
    source_id: Mapped[uuid.UUID]
    record_type: Mapped[str] = mapped_column(String(32))
    external_id: Mapped[str] = mapped_column(String(200))
    source_record_id: Mapped[uuid.UUID]
    checksum: Mapped[str] = mapped_column(CHAR(64))
    normalized_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    # Set once when the payload is purged (ADR-030); the checksum stays.
    normalized_payload_purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    validation_state: Mapped[str] = mapped_column(String(16), server_default=text("'staged'"))
    # The dataset release whose revision carries this record (ADR-024).
    published_version: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("dataset_release.version", ondelete="RESTRICT")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class IngestionIssue(TimestampMixin, Base):
    """A problem found by a run. Never holds input values: field locations and types."""

    __tablename__ = "ingestion_issue"
    __table_args__ = (
        ForeignKeyConstraint(
            ["staging_record_id", "run_id"],
            ["staging_record.id", "staging_record.run_id"],
            name="fk_ingestion_issue_record_run_staging_record",
            ondelete="RESTRICT",
        ),
        Index("ix_ingestion_issue_run_id_severity", "run_id", "severity"),
        Index(
            "ix_ingestion_issue_staging_record_id",
            "staging_record_id",
            postgresql_where=text("staging_record_id IS NOT NULL"),
        ),
        # Unlinked duplicate issues block reconciliation of their external id (ADR-023).
        Index(
            "ix_ingestion_issue_open_unlinked_ref",
            "record_ref",
            postgresql_where=text(
                "resolution = 'open' AND severity = 'error' AND staging_record_id IS NULL"
            ),
        ),
        # One open reconciliation issue per record and code (duplicates come from sync).
        Index(
            "uq_ingestion_issue_open_record_code",
            "staging_record_id",
            "code",
            unique=True,
            postgresql_where=text(
                "resolution = 'open' AND staging_record_id IS NOT NULL"
                " AND code <> 'CONFLICTING_DUPLICATE'"
            ),
        ),
        Index(
            "ix_ingestion_issue_open_errors",
            "run_id",
            postgresql_where=text("resolution = 'open' AND severity = 'error'"),
        ),
        CheckConstraint(f"code ~ '{_CODE}'", name="code_format"),
        CheckConstraint(_in_list("severity", IssueSeverity), name="severity_valid"),
        CheckConstraint(_EXTERNAL_ID.format("record_ref"), name="record_ref_format"),
        CheckConstraint("jsonb_typeof(details) = 'object'", name="details_is_object"),
        CheckConstraint(f"octet_length(details::text) <= {MAX_DETAILS_BYTES}", name="details_size"),
        CheckConstraint(_in_list("resolution", IssueResolution), name="resolution_valid"),
        CheckConstraint(f"resolved_by ~ '{HANDLE_PATTERN}'", name="resolved_by_format"),
        CheckConstraint(
            "(resolution = 'open') = (resolved_by IS NULL)", name="resolution_matches_reviewer"
        ),
        CheckConstraint("(resolved_by IS NULL) = (resolved_at IS NULL)", name="resolution_paired"),
        CheckConstraint(
            "resolution_note IS NULL OR btrim(resolution_note) <> ''", name="note_not_blank"
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ingestion_run.id", ondelete="RESTRICT"))
    staging_record_id: Mapped[uuid.UUID | None]
    code: Mapped[str] = mapped_column(String(40))
    severity: Mapped[str] = mapped_column(String(16))
    record_ref: Mapped[str] = mapped_column(String(200))
    details: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    resolution: Mapped[str] = mapped_column(String(16), server_default=text("'open'"))
    resolved_by: Mapped[str | None] = mapped_column(String(80))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution_note: Mapped[str | None] = mapped_column(String(500))


_RESOLVED_STATE = "outcome IN ('new', 'changed', 'unchanged')"


class StagingReconciliation(TimestampMixin, Base):
    """The latest reconciliation verdict of a staged record (ADR-023).

    Identity and checksums only, never a copy of the plan: publication (03.4) re-derives
    the plan and checks ``state_checksum`` and ``expected_version`` before writing.
    """

    __tablename__ = "staging_reconciliation"
    __table_args__ = (
        CheckConstraint(_in_list("outcome", ReconcileOutcome), name="outcome_valid"),
        CheckConstraint(r"planned_slot ~ '^[a-z0-9]+(-[a-z0-9]+)*$'", name="planned_slot_format"),
        CheckConstraint("(outcome = 'new') = (planned_slot IS NOT NULL)", name="slot_iff_new"),
        CheckConstraint(
            "outcome NOT IN ('changed', 'unchanged') OR match_id IS NOT NULL",
            name="match_for_existing",
        ),
        CheckConstraint(
            "outcome IN ('changed', 'unchanged', 'conflict') OR match_id IS NULL",
            name="match_only_when_known",
        ),
        CheckConstraint(
            f"({_RESOLVED_STATE}) = (state_checksum IS NOT NULL)", name="checksum_iff_planned"
        ),
        CheckConstraint(f"({_RESOLVED_STATE}) = (stage_id IS NOT NULL)", name="stage_iff_planned"),
        CheckConstraint(
            "(match_id IS NOT NULL AND outcome <> 'conflict') = (expected_version IS NOT NULL)",
            name="version_iff_existing",
        ),
        CheckConstraint("expected_version >= 1", name="expected_version_positive"),
        CheckConstraint("state_checksum ~ '^[0-9a-f]{64}$'", name="state_checksum_format"),
        CheckConstraint(f"reconciled_by ~ '{HANDLE_PATTERN}'", name="reconciled_by_format"),
    )

    staging_record_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("staging_record.id", ondelete="RESTRICT"), primary_key=True
    )
    outcome: Mapped[str] = mapped_column(String(16))
    match_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("match.id", ondelete="RESTRICT"))
    planned_slot: Mapped[str | None] = mapped_column(String(40))
    stage_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("stage.id", ondelete="RESTRICT"))
    expected_version: Mapped[int | None] = mapped_column(Integer)
    state_checksum: Mapped[str | None] = mapped_column(CHAR(64))
    reconciled_by: Mapped[str] = mapped_column(String(80))
    reconciled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
