"""ingestion reconciliation

Adds the reconciliation states of a staged record (``quarantined``, ``reconciled``), the
``staging_reconciliation`` table holding each record's latest verdict, and the issue
indexes reconciliation reads (ADR-023). Expand-only.

Guard triggers (SQLSTATE 23000, integrity_constraint_violation):

- a staged record keeps its identity; its state moves staged -> blocked | quarantined |
  reconciled, between quarantined and reconciled, and to blocked; blocked is final;
- a verdict is never deleted and never moves to another staged record.

The downgrade returns quarantined and reconciled records to ``staged`` (their verdicts
are dropped with the table) and restores the 03.1 guard and CHECK.

Revision ID: 1410782612b5
Revises: 5c0e3d7a91b4
Create Date: 2026-12-24 03:19:46.010453+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "1410782612b5"
down_revision: str | Sequence[str] | None = "5c0e3d7a91b4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


STATES_03_1 = "validation_state IN ('staged', 'blocked')"
STATES = "validation_state IN ('staged', 'blocked', 'quarantined', 'reconciled')"
STAGING_GUARD = """
CREATE OR REPLACE FUNCTION ingestion_staging_record_guard() RETURNS trigger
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
       OR (OLD.validation_state = 'blocked' AND NEW.validation_state <> 'blocked')
       OR (OLD.validation_state <> 'staged' AND NEW.validation_state = 'staged') THEN
        RAISE EXCEPTION 'this staging_record change is not allowed'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$
"""
STAGING_GUARD_03_1 = """
CREATE OR REPLACE FUNCTION ingestion_staging_record_guard() RETURNS trigger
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
VERDICT_GUARD = """
CREATE FUNCTION ingestion_reconciliation_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' OR NEW.staging_record_id <> OLD.staging_record_id
       OR NEW.created_at <> OLD.created_at THEN
        RAISE EXCEPTION 'a staging_reconciliation keeps its record and is never deleted'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$
"""


def _swap_state_check(condition: str) -> None:
    op.drop_constraint(op.f("ck_staging_record_state_valid"), "staging_record", type_="check")
    op.create_check_constraint(op.f("ck_staging_record_state_valid"), "staging_record", condition)


def upgrade() -> None:
    """Widen the staged states, then add the verdict table, its guard and the indexes."""
    _swap_state_check(STATES)
    op.execute(STAGING_GUARD)
    op.create_table(
        "staging_reconciliation",
        sa.Column("staging_record_id", sa.Uuid(), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("match_id", sa.Uuid(), nullable=True),
        sa.Column("planned_slot", sa.String(length=40), nullable=True),
        sa.Column("stage_id", sa.Uuid(), nullable=True),
        sa.Column("expected_version", sa.Integer(), nullable=True),
        sa.Column("state_checksum", sa.CHAR(length=64), nullable=True),
        sa.Column("reconciled_by", sa.String(length=80), nullable=False),
        sa.Column("reconciled_at", sa.DateTime(timezone=True), nullable=False),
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
            "(match_id IS NOT NULL AND outcome <> 'conflict') = (expected_version IS NOT NULL)",
            name=op.f("ck_staging_reconciliation_version_iff_existing"),
        ),
        sa.CheckConstraint(
            "(outcome = 'new') = (planned_slot IS NOT NULL)",
            name=op.f("ck_staging_reconciliation_slot_iff_new"),
        ),
        sa.CheckConstraint(
            "(outcome IN ('new', 'changed', 'unchanged')) = (stage_id IS NOT NULL)",
            name=op.f("ck_staging_reconciliation_stage_iff_planned"),
        ),
        sa.CheckConstraint(
            "(outcome IN ('new', 'changed', 'unchanged')) = (state_checksum IS NOT NULL)",
            name=op.f("ck_staging_reconciliation_checksum_iff_planned"),
        ),
        sa.CheckConstraint(
            "outcome IN ('changed', 'unchanged', 'conflict') OR match_id IS NULL",
            name=op.f("ck_staging_reconciliation_match_only_when_known"),
        ),
        sa.CheckConstraint(
            "outcome IN ('new', 'changed', 'unchanged', 'conflict', 'unresolved', 'held')",
            name=op.f("ck_staging_reconciliation_outcome_valid"),
        ),
        sa.CheckConstraint(
            "outcome NOT IN ('changed', 'unchanged') OR match_id IS NOT NULL",
            name=op.f("ck_staging_reconciliation_match_for_existing"),
        ),
        sa.CheckConstraint(
            "planned_slot ~ '^[a-z0-9]+(-[a-z0-9]+)*$'",
            name=op.f("ck_staging_reconciliation_planned_slot_format"),
        ),
        sa.CheckConstraint(
            "reconciled_by ~ '^[a-z][a-z0-9._:-]{0,79}$'",
            name=op.f("ck_staging_reconciliation_reconciled_by_format"),
        ),
        sa.CheckConstraint(
            "state_checksum ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_staging_reconciliation_state_checksum_format"),
        ),
        sa.CheckConstraint(
            "expected_version >= 1",
            name=op.f("ck_staging_reconciliation_expected_version_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["match_id"],
            ["match.id"],
            name=op.f("fk_staging_reconciliation_match_id_match"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["stage_id"],
            ["stage.id"],
            name=op.f("fk_staging_reconciliation_stage_id_stage"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["staging_record_id"],
            ["staging_record.id"],
            name=op.f("fk_staging_reconciliation_staging_record_id_staging_record"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("staging_record_id", name=op.f("pk_staging_reconciliation")),
    )
    op.create_index(
        "ix_ingestion_issue_open_unlinked_ref",
        "ingestion_issue",
        ["record_ref"],
        unique=False,
        postgresql_where=sa.text(
            "resolution = 'open' AND severity = 'error' AND staging_record_id IS NULL"
        ),
    )
    op.create_index(
        "ix_ingestion_issue_staging_record_id",
        "ingestion_issue",
        ["staging_record_id"],
        unique=False,
        postgresql_where=sa.text("staging_record_id IS NOT NULL"),
    )
    op.create_index(
        "uq_ingestion_issue_open_record_code",
        "ingestion_issue",
        ["staging_record_id", "code"],
        unique=True,
        postgresql_where=sa.text(
            "resolution = 'open' AND staging_record_id IS NOT NULL"
            " AND code <> 'CONFLICTING_DUPLICATE'"
        ),
    )
    op.execute(VERDICT_GUARD)
    op.execute(
        "CREATE TRIGGER trg_staging_reconciliation_guard BEFORE UPDATE OR DELETE"
        " ON staging_reconciliation FOR EACH ROW EXECUTE FUNCTION ingestion_reconciliation_guard()"
    )


def downgrade() -> None:
    """Drop the indexes and the verdicts, return reconciled records to ``staged``, and
    restore the 03.1 guard and CHECK."""
    op.execute("DROP TRIGGER trg_staging_reconciliation_guard ON staging_reconciliation")
    op.execute("DROP FUNCTION ingestion_reconciliation_guard()")
    op.drop_index(
        "uq_ingestion_issue_open_record_code",
        table_name="ingestion_issue",
        postgresql_where=sa.text(
            "resolution = 'open' AND staging_record_id IS NOT NULL"
            " AND code <> 'CONFLICTING_DUPLICATE'"
        ),
    )
    op.drop_index(
        "ix_ingestion_issue_staging_record_id",
        table_name="ingestion_issue",
        postgresql_where=sa.text("staging_record_id IS NOT NULL"),
    )
    op.drop_index(
        "ix_ingestion_issue_open_unlinked_ref",
        table_name="ingestion_issue",
        postgresql_where=sa.text(
            "resolution = 'open' AND severity = 'error' AND staging_record_id IS NULL"
        ),
    )
    op.drop_table("staging_reconciliation")
    op.execute("ALTER TABLE staging_record DISABLE TRIGGER trg_staging_record_guard")
    op.execute(
        "UPDATE staging_record SET validation_state = 'staged'"
        " WHERE validation_state IN ('quarantined', 'reconciled')"
    )
    op.execute("ALTER TABLE staging_record ENABLE TRIGGER trg_staging_record_guard")
    op.execute(STAGING_GUARD_03_1)
    _swap_state_check(STATES_03_1)
