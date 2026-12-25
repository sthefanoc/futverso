"""source takedown and staged purge

Adds ``staging_record.normalized_payload_purged_at`` and the ``source_takedown`` table
(ADR-030). Expand-only.

Guard triggers (SQLSTATE 23000, integrity_constraint_violation):

- ``staging_record``: the 03.4a rules, plus one more allowed change: a one-way purge
  that drops the payload and sets ``normalized_payload_purged_at`` once, with nothing
  else changed in the same update. The checksum always stays.
- ``source_takedown``: rows are never updated or deleted.

The downgrade drops the takedown table (its rows included), restores the 03.4a guard and
drops the purge column. It is lossy: purged records keep a NULL payload (the column was
already nullable), and their purge time is gone; upgrading again marks every record
without a payload as purged at the upgrade time.

Revision ID: 13e1b805751d
Revises: 17eccb739232
Create Date: 2026-12-25 15:00:00.000000+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "13e1b805751d"
down_revision: str | Sequence[str] | None = "17eccb739232"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_GUARD = """
CREATE OR REPLACE FUNCTION ingestion_staging_record_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'staging_record rows cannot be deleted'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF (NEW.id, NEW.staged_seq, NEW.run_id, NEW.source_id, NEW.record_type, NEW.external_id,
        NEW.source_record_id, NEW.checksum, {payload}NEW.created_at)
       IS DISTINCT FROM
       (OLD.id, OLD.staged_seq, OLD.run_id, OLD.source_id, OLD.record_type, OLD.external_id,
        OLD.source_record_id, OLD.checksum, {old_payload}OLD.created_at)
       OR (OLD.validation_state = 'blocked' AND NEW.validation_state <> 'blocked')
       OR (OLD.validation_state <> 'staged' AND NEW.validation_state = 'staged')
       OR (OLD.validation_state = 'published'
           AND (NEW.validation_state, NEW.published_version)
               IS DISTINCT FROM ('published', OLD.published_version))
       OR (NEW.validation_state = 'published' AND OLD.validation_state NOT IN
           ('reconciled', 'published')){purge} THEN
        RAISE EXCEPTION 'this staging_record change is not allowed'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$
"""
# The payload columns change only by the purge, and the purge changes nothing else.
_PURGE = """
       OR ((NEW.normalized_payload, NEW.normalized_payload_purged_at)
               IS DISTINCT FROM (OLD.normalized_payload, OLD.normalized_payload_purged_at)
           AND NOT (OLD.normalized_payload IS NOT NULL AND NEW.normalized_payload IS NULL
                    AND OLD.normalized_payload_purged_at IS NULL
                    AND NEW.normalized_payload_purged_at IS NOT NULL
                    AND (NEW.validation_state, NEW.published_version)
                        IS NOT DISTINCT FROM (OLD.validation_state, OLD.published_version)))"""
STAGING_GUARD = _GUARD.format(payload="", old_payload="", purge=_PURGE)
# The 03.4a guard (``31242df169d0``), restored by the downgrade.
STAGING_GUARD_03_4 = _GUARD.format(
    payload="NEW.normalized_payload, ", old_payload="OLD.normalized_payload, ", purge=""
)
TAKEDOWN_GUARD = """
CREATE FUNCTION provenance_source_takedown_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'source_takedown rows are append-only'
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$
"""


def upgrade() -> None:
    """Add the purge column, its checks and guard, then the takedown table and guard."""
    op.add_column(
        "staging_record",
        sa.Column("normalized_payload_purged_at", sa.DateTime(timezone=True), nullable=True),
    )
    # Only after a downgrade can a record lack its payload (the 03.4a guard allows it).
    op.execute(
        "UPDATE staging_record SET normalized_payload_purged_at = now()"
        " WHERE normalized_payload IS NULL"
    )
    op.create_check_constraint(
        op.f("ck_staging_record_purged_has_no_payload"),
        "staging_record",
        "normalized_payload_purged_at IS NULL OR normalized_payload IS NULL",
    )
    op.create_check_constraint(
        op.f("ck_staging_record_payload_or_purged"),
        "staging_record",
        "normalized_payload IS NOT NULL OR normalized_payload_purged_at IS NOT NULL",
    )
    op.execute(STAGING_GUARD)
    op.create_table(
        "source_takedown",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("seq", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("season_id", sa.Uuid(), nullable=True),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("actor", sa.String(length=80), nullable=False),
        sa.Column("effective_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "action IN ('withhold', 'reinstate')", name=op.f("ck_source_takedown_action_valid")
        ),
        sa.CheckConstraint(
            "btrim(reason) <> '' AND reason !~ '[[:cntrl:]]'",
            name=op.f("ck_source_takedown_reason_not_blank"),
        ),
        sa.CheckConstraint(
            "actor ~ '^[a-z][a-z0-9._:-]{0,79}$'", name=op.f("ck_source_takedown_actor_format")
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["source.id"],
            name=op.f("fk_source_takedown_source_id_source"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_takedown")),
    )
    op.create_index(
        "ix_source_takedown_source_id_season_id_seq",
        "source_takedown",
        ["source_id", "season_id", "seq"],
        unique=False,
    )
    op.execute(TAKEDOWN_GUARD)
    op.execute(
        "CREATE TRIGGER trg_source_takedown_guard BEFORE UPDATE OR DELETE ON source_takedown"
        " FOR EACH ROW EXECUTE FUNCTION provenance_source_takedown_guard()"
    )


def downgrade() -> None:
    """Drop the takedown table; restore the 03.4a guard; drop the purge column (lossy)."""
    op.execute("DROP TRIGGER trg_source_takedown_guard ON source_takedown")
    op.execute("DROP FUNCTION provenance_source_takedown_guard()")
    op.drop_index("ix_source_takedown_source_id_season_id_seq", table_name="source_takedown")
    op.drop_table("source_takedown")
    op.execute(STAGING_GUARD_03_4)
    op.drop_constraint(op.f("ck_staging_record_payload_or_purged"), "staging_record", type_="check")
    op.drop_constraint(
        op.f("ck_staging_record_purged_has_no_payload"), "staging_record", type_="check"
    )
    op.drop_column("staging_record", "normalized_payload_purged_at")
