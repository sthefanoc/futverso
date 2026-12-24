"""ingestion publication

Adds the ``published`` state of a staged record and ``published_version``, the dataset
release whose revision carries the record (ADR-024). Expand-only.

Guard trigger (SQLSTATE 23000, integrity_constraint_violation): a staged record keeps its
identity; its state moves staged -> blocked | quarantined | reconciled, between
quarantined and reconciled, to blocked, and reconciled -> published; blocked and
published are final; ``published_version`` is set once, with the move to published.

The downgrade returns published records to ``reconciled`` and restores the 03.3a guard
and CHECK.

Revision ID: 31242df169d0
Revises: 1410782612b5
Create Date: 2026-12-24 12:00:00.000000+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "31242df169d0"
down_revision: str | Sequence[str] | None = "1410782612b5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


STATES_03_3 = "validation_state IN ('staged', 'blocked', 'quarantined', 'reconciled')"
STATES = "validation_state IN ('staged', 'blocked', 'quarantined', 'reconciled', 'published')"
_IDENTITY = """
    IF (NEW.id, NEW.staged_seq, NEW.run_id, NEW.source_id, NEW.record_type, NEW.external_id,
        NEW.source_record_id, NEW.checksum, NEW.normalized_payload, NEW.created_at)
       IS DISTINCT FROM
       (OLD.id, OLD.staged_seq, OLD.run_id, OLD.source_id, OLD.record_type, OLD.external_id,
        OLD.source_record_id, OLD.checksum, OLD.normalized_payload, OLD.created_at)
       OR (OLD.validation_state = 'blocked' AND NEW.validation_state <> 'blocked')
       OR (OLD.validation_state <> 'staged' AND NEW.validation_state = 'staged')"""
_GUARD = """
CREATE OR REPLACE FUNCTION ingestion_staging_record_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'staging_record rows cannot be deleted'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;{identity}{extra} THEN
        RAISE EXCEPTION 'this staging_record change is not allowed'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$
"""
STAGING_GUARD = _GUARD.format(
    identity=_IDENTITY,
    extra="""
       OR (OLD.validation_state = 'published'
           AND (NEW.validation_state, NEW.published_version)
               IS DISTINCT FROM ('published', OLD.published_version))
       OR (NEW.validation_state = 'published' AND OLD.validation_state NOT IN
           ('reconciled', 'published'))""",
)
STAGING_GUARD_03_3 = _GUARD.format(identity=_IDENTITY, extra="")


def _swap_state_check(condition: str) -> None:
    op.drop_constraint(op.f("ck_staging_record_state_valid"), "staging_record", type_="check")
    op.create_check_constraint(op.f("ck_staging_record_state_valid"), "staging_record", condition)


def upgrade() -> None:
    """Add the published version and state, then the guard that keeps them final."""
    op.add_column("staging_record", sa.Column("published_version", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        op.f("fk_staging_record_published_version_dataset_release"),
        "staging_record",
        "dataset_release",
        ["published_version"],
        ["version"],
        ondelete="RESTRICT",
    )
    _swap_state_check(STATES)
    op.create_check_constraint(
        op.f("ck_staging_record_published_iff_version"),
        "staging_record",
        "(validation_state = 'published') = (published_version IS NOT NULL)",
    )
    op.execute(STAGING_GUARD)


def downgrade() -> None:
    """Return published records to ``reconciled``; restore the 03.3a guard and CHECK."""
    op.execute("ALTER TABLE staging_record DISABLE TRIGGER trg_staging_record_guard")
    op.execute(
        "UPDATE staging_record SET validation_state = 'reconciled', published_version = NULL"
        " WHERE validation_state = 'published'"
    )
    op.execute("ALTER TABLE staging_record ENABLE TRIGGER trg_staging_record_guard")
    op.execute(STAGING_GUARD_03_3)
    op.drop_constraint(
        op.f("ck_staging_record_published_iff_version"), "staging_record", type_="check"
    )
    _swap_state_check(STATES_03_3)
    op.drop_constraint(
        op.f("fk_staging_record_published_version_dataset_release"),
        "staging_record",
        type_="foreignkey",
    )
    op.drop_column("staging_record", "published_version")
