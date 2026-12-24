"""ingestion staging

Creates ingestion_run (one resumable run of a provider over a scope), staging_record
(normalised records with the checksum reimports compare against) and ingestion_issue
(problems found by a run), plus the additive unique key source_record (id, source_id)
that staging_record's composite foreign key references (ADR-022).

Guard triggers (SQLSTATE 23000, integrity_constraint_violation):

- a run is never deleted; its identity never changes, its counters never decrease and
  its status follows running -> succeeded | failed, failed -> running (a resume);
- a staged record is never deleted; only its state changes, staged -> blocked;
- an issue is never deleted; its identity never changes and it is resolved once,
  open -> resolved | ignored.

Revision ID: 5c0e3d7a91b4
Revises: 00ea59b095b0
Create Date: 2026-12-24 00:47:52.650150+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "5c0e3d7a91b4"
down_revision: str | Sequence[str] | None = "00ea59b095b0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


RUN_GUARD_FUNCTION = """
CREATE FUNCTION ingestion_run_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'ingestion_run rows cannot be deleted'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF (NEW.id, NEW.source_id, NEW.scope, NEW.created_by, NEW.started_at, NEW.created_at)
       IS DISTINCT FROM
       (OLD.id, OLD.source_id, OLD.scope, OLD.created_by, OLD.started_at, OLD.created_at)
       OR NEW.pages_done < OLD.pages_done OR NEW.records_seen < OLD.records_seen
       OR NEW.records_staged < OLD.records_staged
       OR NEW.records_unchanged < OLD.records_unchanged
       OR NEW.records_rejected < OLD.records_rejected THEN
        RAISE EXCEPTION 'ingestion_run identity is immutable and its counters only grow'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF OLD.status <> NEW.status AND (OLD.status, NEW.status) NOT IN
       (('running', 'succeeded'), ('running', 'failed'), ('failed', 'running')) THEN
        RAISE EXCEPTION 'this ingestion_run status change is not allowed'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF OLD.status <> 'running' AND NEW.status = OLD.status
       AND (NEW.*) IS DISTINCT FROM (OLD.*) THEN
        RAISE EXCEPTION 'a finished ingestion_run is immutable'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$
"""
STAGING_GUARD_FUNCTION = """
CREATE FUNCTION ingestion_staging_record_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'staging_record rows cannot be deleted'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF (NEW.id, NEW.staged_seq, NEW.run_id, NEW.source_id, NEW.record_type, NEW.external_id,
        NEW.source_record_id, NEW.checksum, NEW.normalized_payload, NEW.created_at)
       IS DISTINCT FROM
       (OLD.id, OLD.staged_seq, OLD.run_id, OLD.source_id, OLD.record_type, OLD.external_id,
        OLD.source_record_id, OLD.checksum, OLD.normalized_payload, OLD.created_at)
       OR (OLD.validation_state, NEW.validation_state) NOT IN
          (('staged', 'staged'), ('staged', 'blocked'), ('blocked', 'blocked')) THEN
        RAISE EXCEPTION 'a staging_record only moves from staged to blocked'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$
"""
ISSUE_GUARD_FUNCTION = """
CREATE FUNCTION ingestion_issue_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'ingestion_issue rows cannot be deleted'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF (NEW.id, NEW.run_id, NEW.staging_record_id, NEW.code, NEW.severity, NEW.record_ref,
        NEW.details, NEW.created_at)
       IS DISTINCT FROM
       (OLD.id, OLD.run_id, OLD.staging_record_id, OLD.code, OLD.severity, OLD.record_ref,
        OLD.details, OLD.created_at)
       OR OLD.resolution <> 'open' OR NEW.resolution = 'open' THEN
        RAISE EXCEPTION 'an ingestion_issue is only resolved once'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$
"""
FUNCTIONS = {
    "ingestion_run_guard": RUN_GUARD_FUNCTION,
    "ingestion_staging_record_guard": STAGING_GUARD_FUNCTION,
    "ingestion_issue_guard": ISSUE_GUARD_FUNCTION,
}
# trigger -> (table, function)
TRIGGERS = {
    "trg_ingestion_run_guard": ("ingestion_run", "ingestion_run_guard"),
    "trg_staging_record_guard": ("staging_record", "ingestion_staging_record_guard"),
    "trg_ingestion_issue_guard": ("ingestion_issue", "ingestion_issue_guard"),
}


def upgrade() -> None:
    """Create the unique key, the tables, then the guard functions and triggers."""
    # ### commands auto generated by Alembic - please adjust! ###
    op.create_table(
        "ingestion_run",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("scope", sa.String(length=120), nullable=False),
        sa.Column(
            "status", sa.String(length=16), server_default=sa.text("'running'"), nullable=False
        ),
        sa.Column("cursor", sa.String(length=500), nullable=True),
        sa.Column("pages_done", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("records_seen", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("records_staged", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("records_unchanged", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("records_rejected", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("error_code", sa.String(length=40), nullable=True),
        sa.Column("created_by", sa.String(length=80), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(status = 'failed') = (error_code IS NOT NULL)",
            name=op.f("ck_ingestion_run_error_iff_failed"),
        ),
        sa.CheckConstraint(
            "(status = 'running') = (ended_at IS NULL)",
            name=op.f("ck_ingestion_run_ended_iff_finished"),
        ),
        sa.CheckConstraint(
            "created_by ~ '^[a-z][a-z0-9._:-]{0,79}$'",
            name=op.f("ck_ingestion_run_created_by_format"),
        ),
        sa.CheckConstraint(
            "cursor !~ '[[:cntrl:][:space:]@]' AND cursor !~ '://'",
            name=op.f("ck_ingestion_run_cursor_format"),
        ),
        sa.CheckConstraint(
            "error_code ~ '^[A-Z][A-Z0-9_]{0,39}$'", name=op.f("ck_ingestion_run_error_code_format")
        ),
        sa.CheckConstraint(
            "scope ~ '^[a-z][a-z0-9_]*:[A-Za-z0-9][A-Za-z0-9._:/-]{0,110}$'",
            name=op.f("ck_ingestion_run_scope_format"),
        ),
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'failed')",
            name=op.f("ck_ingestion_run_status_valid"),
        ),
        sa.CheckConstraint(
            "ended_at >= started_at", name=op.f("ck_ingestion_run_ended_after_started")
        ),
        sa.CheckConstraint(
            "pages_done >= 0", name=op.f("ck_ingestion_run_pages_done_non_negative")
        ),
        sa.CheckConstraint(
            "records_rejected >= 0", name=op.f("ck_ingestion_run_records_rejected_non_negative")
        ),
        sa.CheckConstraint(
            "records_seen = records_staged + records_unchanged + records_rejected",
            name=op.f("ck_ingestion_run_counts_add_up"),
        ),
        sa.CheckConstraint(
            "records_seen >= 0", name=op.f("ck_ingestion_run_records_seen_non_negative")
        ),
        sa.CheckConstraint(
            "records_staged >= 0", name=op.f("ck_ingestion_run_records_staged_non_negative")
        ),
        sa.CheckConstraint(
            "records_unchanged >= 0", name=op.f("ck_ingestion_run_records_unchanged_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["source.id"],
            name=op.f("fk_ingestion_run_source_id_source"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ingestion_run")),
        sa.UniqueConstraint("id", "source_id", name=op.f("uq_ingestion_run_id_source_id")),
    )
    op.create_index(
        "ix_ingestion_run_source_id_started_at",
        "ingestion_run",
        ["source_id", "started_at"],
        unique=False,
    )
    op.create_index(
        "uq_ingestion_run_source_id_scope_running",
        "ingestion_run",
        ["source_id", "scope"],
        unique=True,
        postgresql_where=sa.text("status = 'running'"),
    )
    op.create_unique_constraint(
        op.f("uq_source_record_id_source_id"), "source_record", ["id", "source_id"]
    )
    op.create_table(
        "staging_record",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("staged_seq", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("record_type", sa.String(length=32), nullable=False),
        sa.Column("external_id", sa.String(length=200), nullable=False),
        sa.Column("source_record_id", sa.Uuid(), nullable=False),
        sa.Column("checksum", sa.CHAR(length=64), nullable=False),
        sa.Column(
            "normalized_payload",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column(
            "validation_state",
            sa.String(length=16),
            server_default=sa.text("'staged'"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "checksum ~ '^[0-9a-f]{64}$'", name=op.f("ck_staging_record_checksum_format")
        ),
        sa.CheckConstraint(
            "external_id <> '' AND btrim(external_id) = external_id"
            " AND external_id !~ '[[:cntrl:]]'",
            name=op.f("ck_staging_record_external_id_format"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(normalized_payload) = 'object'",
            name=op.f("ck_staging_record_payload_is_object"),
        ),
        sa.CheckConstraint(
            "record_type IN ('match')", name=op.f("ck_staging_record_record_type_valid")
        ),
        sa.CheckConstraint(
            "validation_state IN ('staged', 'blocked')", name=op.f("ck_staging_record_state_valid")
        ),
        sa.CheckConstraint(
            "octet_length(normalized_payload::text) <= 131072",
            name=op.f("ck_staging_record_payload_size"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id", "source_id"],
            ["ingestion_run.id", "ingestion_run.source_id"],
            name="fk_staging_record_run_source_ingestion_run",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["source_record_id", "source_id"],
            ["source_record.id", "source_record.source_id"],
            name="fk_staging_record_record_source_source_record",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_staging_record")),
        sa.UniqueConstraint("id", "run_id", name=op.f("uq_staging_record_id_run_id")),
        sa.UniqueConstraint(
            "run_id",
            "record_type",
            "external_id",
            name=op.f("uq_staging_record_run_id_record_type_external_id"),
        ),
    )
    op.create_index(
        "ix_staging_record_latest",
        "staging_record",
        ["source_id", "record_type", "external_id", sa.literal_column("staged_seq DESC")],
        unique=False,
    )
    op.create_table(
        "ingestion_issue",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("staging_record_id", sa.Uuid(), nullable=True),
        sa.Column("code", sa.String(length=40), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("record_ref", sa.String(length=200), nullable=False),
        sa.Column(
            "details", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True
        ),
        sa.Column(
            "resolution", sa.String(length=16), server_default=sa.text("'open'"), nullable=False
        ),
        sa.Column("resolved_by", sa.String(length=80), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolution_note", sa.String(length=500), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(resolution = 'open') = (resolved_by IS NULL)",
            name=op.f("ck_ingestion_issue_resolution_matches_reviewer"),
        ),
        sa.CheckConstraint(
            "code ~ '^[A-Z][A-Z0-9_]{0,39}$'", name=op.f("ck_ingestion_issue_code_format")
        ),
        sa.CheckConstraint(
            "jsonb_typeof(details) = 'object'", name=op.f("ck_ingestion_issue_details_is_object")
        ),
        sa.CheckConstraint(
            "record_ref <> '' AND btrim(record_ref) = record_ref AND record_ref !~ '[[:cntrl:]]'",
            name=op.f("ck_ingestion_issue_record_ref_format"),
        ),
        sa.CheckConstraint(
            "resolution IN ('open', 'resolved', 'ignored')",
            name=op.f("ck_ingestion_issue_resolution_valid"),
        ),
        sa.CheckConstraint(
            "resolution_note IS NULL OR btrim(resolution_note) <> ''",
            name=op.f("ck_ingestion_issue_note_not_blank"),
        ),
        sa.CheckConstraint(
            "resolved_by ~ '^[a-z][a-z0-9._:-]{0,79}$'",
            name=op.f("ck_ingestion_issue_resolved_by_format"),
        ),
        sa.CheckConstraint(
            "severity IN ('error', 'warning')", name=op.f("ck_ingestion_issue_severity_valid")
        ),
        sa.CheckConstraint(
            "(resolved_by IS NULL) = (resolved_at IS NULL)",
            name=op.f("ck_ingestion_issue_resolution_paired"),
        ),
        sa.CheckConstraint(
            "octet_length(details::text) <= 8192", name=op.f("ck_ingestion_issue_details_size")
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["ingestion_run.id"],
            name=op.f("fk_ingestion_issue_run_id_ingestion_run"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["staging_record_id", "run_id"],
            ["staging_record.id", "staging_record.run_id"],
            name="fk_ingestion_issue_record_run_staging_record",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ingestion_issue")),
    )
    op.create_index(
        "ix_ingestion_issue_open_errors",
        "ingestion_issue",
        ["run_id"],
        unique=False,
        postgresql_where=sa.text("resolution = 'open' AND severity = 'error'"),
    )
    op.create_index(
        "ix_ingestion_issue_run_id_severity",
        "ingestion_issue",
        ["run_id", "severity"],
        unique=False,
    )
    # ### end Alembic commands ###
    for function in FUNCTIONS.values():
        op.execute(function)
    for trigger, (table, function) in TRIGGERS.items():
        op.execute(
            f"CREATE TRIGGER {trigger} BEFORE UPDATE OR DELETE ON {table}"
            f" FOR EACH ROW EXECUTE FUNCTION {function}()"
        )


def downgrade() -> None:
    """Drop the triggers, functions, tables and the unique key (reverse order)."""
    for trigger, (table, _) in TRIGGERS.items():
        op.execute(f"DROP TRIGGER {trigger} ON {table}")
    for function in FUNCTIONS:
        op.execute(f"DROP FUNCTION {function}()")
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_index("ix_ingestion_issue_run_id_severity", table_name="ingestion_issue")
    op.drop_index(
        "ix_ingestion_issue_open_errors",
        table_name="ingestion_issue",
        postgresql_where=sa.text("resolution = 'open' AND severity = 'error'"),
    )
    op.drop_table("ingestion_issue")
    op.drop_index("ix_staging_record_latest", table_name="staging_record")
    op.drop_table("staging_record")
    op.drop_constraint(op.f("uq_source_record_id_source_id"), "source_record", type_="unique")
    op.drop_index(
        "uq_ingestion_run_source_id_scope_running",
        table_name="ingestion_run",
        postgresql_where=sa.text("status = 'running'"),
    )
    op.drop_index("ix_ingestion_run_source_id_started_at", table_name="ingestion_run")
    op.drop_table("ingestion_run")
    # ### end Alembic commands ###
