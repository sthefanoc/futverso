"""matches

Creates dataset_release (one gapless, commit-ordered publication version), match (the
immutable identity of a fixture plus the current projection) and match_revision (every
observed state, append-only), with the triggers that enforce ADR-008:

- dataset_release and match_revision rows are immutable;
- a match is never deleted, its identity never changes and its projection only moves
  forward;
- at COMMIT, every match points at its latest revision and its projection copies
  (status, kickoff) equal that revision (deferred constraint triggers).

Revision ID: f9bcbf0100bc
Revises: 4270b90f978f
Create Date: 2026-12-23 18:44:44.153329+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f9bcbf0100bc"
down_revision: str | Sequence[str] | None = "4270b90f978f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# SQLSTATE 23000 (integrity_constraint_violation) surfaces as sqlalchemy.exc.IntegrityError.
# TRUNCATE is not a row operation: it stays available to tests, migrations and
# administrators (the application role loses it with least-privilege roles).
ROW_IMMUTABLE_FUNCTION = """
CREATE FUNCTION matches_row_immutable() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% rows are immutable', TG_TABLE_NAME
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$
"""
MATCH_GUARD_FUNCTION = """
CREATE FUNCTION matches_match_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'match rows cannot be deleted'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF (NEW.id, NEW.season_id, NEW.stage_id, NEW.round_id, NEW.home_participation_id,
        NEW.away_participation_id, NEW.leg, NEW.slot)
       IS DISTINCT FROM
       (OLD.id, OLD.season_id, OLD.stage_id, OLD.round_id, OLD.home_participation_id,
        OLD.away_participation_id, OLD.leg, OLD.slot) THEN
        RAISE EXCEPTION 'match identity is immutable'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.current_version <= OLD.current_version THEN
        RAISE EXCEPTION 'the match projection only moves forward'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$
"""
# Re-reads the committed-to-be state (never trusts a possibly stale NEW): the match points
# at a revision of its own, that revision is the latest, and the copies equal it.
CHECK_PROJECTION_FUNCTION = """
CREATE FUNCTION matches_check_projection() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    target uuid;
    m match%ROWTYPE;
    r match_revision%ROWTYPE;
    latest integer;
BEGIN
    IF TG_TABLE_NAME = 'match' THEN
        target := NEW.id;
    ELSE
        target := NEW.match_id;
    END IF;
    SELECT * INTO m FROM match WHERE id = target;
    SELECT * INTO r FROM match_revision WHERE id = m.current_revision_id;
    SELECT max(version) INTO latest FROM match_revision WHERE match_id = target;
    IF r.id IS NULL OR r.match_id <> m.id OR r.version <> m.current_version
       OR latest IS DISTINCT FROM m.current_version
       OR (r.status, r.time_precision, r.local_date, r.scheduled_at)
          IS DISTINCT FROM (m.status, m.time_precision, m.local_date, m.scheduled_at) THEN
        RAISE EXCEPTION 'match projection is inconsistent with its latest revision'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NULL;
END;
$$
"""
TRIGGERS = (
    """
CREATE TRIGGER trg_dataset_release_immutable
BEFORE UPDATE OR DELETE ON dataset_release
FOR EACH ROW EXECUTE FUNCTION matches_row_immutable()
""",
    """
CREATE TRIGGER trg_match_revision_immutable
BEFORE UPDATE OR DELETE ON match_revision
FOR EACH ROW EXECUTE FUNCTION matches_row_immutable()
""",
    """
CREATE TRIGGER trg_match_guard
BEFORE UPDATE OR DELETE ON match
FOR EACH ROW EXECUTE FUNCTION matches_match_guard()
""",
    """
CREATE CONSTRAINT TRIGGER trg_match_projection_consistent
AFTER INSERT OR UPDATE ON match
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION matches_check_projection()
""",
    """
CREATE CONSTRAINT TRIGGER trg_match_revision_projection_consistent
AFTER INSERT ON match_revision
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION matches_check_projection()
""",
)
TRIGGER_TABLES = {
    "trg_dataset_release_immutable": "dataset_release",
    "trg_match_revision_immutable": "match_revision",
    "trg_match_guard": "match",
    "trg_match_projection_consistent": "match",
    "trg_match_revision_projection_consistent": "match_revision",
}
FUNCTIONS = ("matches_row_immutable", "matches_match_guard", "matches_check_projection")


def upgrade() -> None:
    """Create the match tables, the projection pointer and the ADR-008 triggers."""
    op.create_table(
        "dataset_release",
        sa.Column("version", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("cause", sa.String(length=16), nullable=False),
        sa.Column("created_by", sa.String(length=80), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column(
            "published_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "cause IN ('ingestion', 'correction', 'manual', 'seed')",
            name=op.f("ck_dataset_release_cause_valid"),
        ),
        sa.CheckConstraint(
            "created_by ~ '^[a-z][a-z0-9._:-]{0,79}$'",
            name=op.f("ck_dataset_release_created_by_format"),
        ),
        sa.CheckConstraint(
            "note IS NULL OR btrim(note) <> ''", name=op.f("ck_dataset_release_note_not_blank")
        ),
        sa.CheckConstraint("version >= 1", name=op.f("ck_dataset_release_version_positive")),
        sa.PrimaryKeyConstraint("version", name=op.f("pk_dataset_release")),
    )
    op.create_table(
        "match",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("season_id", sa.Uuid(), nullable=False),
        sa.Column("stage_id", sa.Uuid(), nullable=False),
        sa.Column("round_id", sa.Uuid(), nullable=True),
        sa.Column("home_participation_id", sa.Uuid(), nullable=False),
        sa.Column("away_participation_id", sa.Uuid(), nullable=False),
        sa.Column("leg", sa.SmallInteger(), nullable=True),
        sa.Column("slot", sa.String(length=40), nullable=True),
        sa.Column("current_revision_id", sa.Uuid(), nullable=False),
        sa.Column("current_version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("time_precision", sa.String(length=16), nullable=False),
        sa.Column("local_date", sa.Date(), nullable=True),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "sort_on",
            sa.Date(),
            sa.Computed("COALESCE(local_date, '9999-12-31'::date)", persisted=True),
            nullable=False,
        ),
        sa.Column(
            "sort_at",
            sa.DateTime(timezone=True),
            sa.Computed(
                "COALESCE(scheduled_at, timezone('UTC'::text, '9999-12-31 "
                "23:59:59.999999'::timestamp without time zone))",
                persisted=True,
            ),
            nullable=False,
        ),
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
        sa.CheckConstraint("slot ~ '^[a-z0-9]+(-[a-z0-9]+)*$'", name=op.f("ck_match_slot_format")),
        sa.CheckConstraint(
            "status IN ('scheduled', 'live', 'suspended', 'postponed', 'cancelled', 'finished', "
            "'awarded', 'abandoned')",
            name=op.f("ck_match_status_valid"),
        ),
        sa.CheckConstraint(
            "time_precision IN ('exact', 'date_only', 'unknown')",
            name=op.f("ck_match_time_precision_valid"),
        ),
        sa.CheckConstraint("current_version >= 1", name=op.f("ck_match_current_version_positive")),
        sa.CheckConstraint(
            "home_participation_id <> away_participation_id",
            name=op.f("ck_match_distinct_participants"),
        ),
        sa.CheckConstraint("leg >= 1", name=op.f("ck_match_leg_positive")),
        sa.ForeignKeyConstraint(
            ["round_id", "stage_id"],
            ["round.id", "round.stage_id"],
            name="fk_match_round_id_stage_id_round",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["stage_id", "away_participation_id"],
            ["stage_membership.stage_id", "stage_membership.participation_id"],
            name="fk_match_stage_id_away_participation_id_stage_membership",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["stage_id", "home_participation_id"],
            ["stage_membership.stage_id", "stage_membership.participation_id"],
            name="fk_match_stage_id_home_participation_id_stage_membership",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["stage_id", "season_id"],
            ["stage.id", "stage.season_id"],
            name="fk_match_stage_id_season_id_stage",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_match")),
        sa.UniqueConstraint("stage_id", "slot", name=op.f("uq_match_stage_id_slot")),
    )
    op.create_index(
        op.f("ix_match_away_participation_id"), "match", ["away_participation_id"], unique=False
    )
    op.create_index(
        op.f("ix_match_home_participation_id"), "match", ["home_participation_id"], unique=False
    )
    op.create_index(
        "ix_match_season_id_sort_on_sort_at_id",
        "match",
        ["season_id", "sort_on", "sort_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_match_sort_on_sort_at_id", "match", ["sort_on", "sort_at", "id"], unique=False
    )
    op.create_index("ix_match_stage_id_round_id", "match", ["stage_id", "round_id"], unique=False)
    op.create_table(
        "match_revision",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("match_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("dataset_version", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("time_precision", sa.String(length=16), nullable=False),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("local_date", sa.Date(), nullable=True),
        sa.Column("venue_id", sa.Uuid(), nullable=True),
        sa.Column("neutral_venue", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("home_goals", sa.SmallInteger(), nullable=True),
        sa.Column("away_goals", sa.SmallInteger(), nullable=True),
        sa.Column("home_extra_time_goals", sa.SmallInteger(), nullable=True),
        sa.Column("away_extra_time_goals", sa.SmallInteger(), nullable=True),
        sa.Column("home_penalties", sa.SmallInteger(), nullable=True),
        sa.Column("away_penalties", sa.SmallInteger(), nullable=True),
        sa.Column("counted", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("checksum", sa.CHAR(length=64), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(time_precision = 'exact' AND scheduled_at IS NOT NULL AND local_date IS NOT NULL) "
            "OR (time_precision = 'date_only' AND scheduled_at IS NULL AND local_date IS NOT "
            "NULL) OR (time_precision = 'unknown' AND scheduled_at IS NULL AND local_date IS "
            "NULL)",
            name=op.f("ck_match_revision_kickoff_matches_precision"),
        ),
        sa.CheckConstraint(
            "NOT counted OR (status IN ('finished', 'awarded') AND home_goals IS NOT NULL)",
            name=op.f("ck_match_revision_counted_only_for_results"),
        ),
        sa.CheckConstraint(
            "checksum ~ '^[0-9a-f]{64}$'", name=op.f("ck_match_revision_checksum_format")
        ),
        sa.CheckConstraint(
            "local_date BETWEEN '1850-01-01' AND '2199-12-31'",
            name=op.f("ck_match_revision_local_date_plausible"),
        ),
        sa.CheckConstraint(
            "note IS NULL OR btrim(note) <> ''", name=op.f("ck_match_revision_note_not_blank")
        ),
        sa.CheckConstraint(
            "scheduled_at BETWEEN '1850-01-01 00:00:00+00' AND '2199-12-31 23:59:59+00'",
            name=op.f("ck_match_revision_scheduled_at_plausible"),
        ),
        sa.CheckConstraint(
            "status <> 'finished' OR home_goals IS NOT NULL",
            name=op.f("ck_match_revision_finished_has_goals"),
        ),
        sa.CheckConstraint(
            "status <> 'finished' OR home_penalties IS NULL OR home_penalties <> away_penalties",
            name=op.f("ck_match_revision_finished_shootout_has_winner"),
        ),
        sa.CheckConstraint(
            "status IN ('scheduled', 'live', 'suspended', 'postponed', 'cancelled', 'finished', "
            "'awarded', 'abandoned')",
            name=op.f("ck_match_revision_status_valid"),
        ),
        sa.CheckConstraint(
            "status NOT IN ('scheduled', 'postponed', 'cancelled') OR (home_goals IS NULL AND "
            "away_goals IS NULL AND home_extra_time_goals IS NULL AND away_extra_time_goals IS "
            "NULL AND home_penalties IS NULL AND away_penalties IS NULL)",
            name=op.f("ck_match_revision_no_score_before_play"),
        ),
        sa.CheckConstraint(
            "time_precision IN ('exact', 'date_only', 'unknown')",
            name=op.f("ck_match_revision_time_precision_valid"),
        ),
        sa.CheckConstraint(
            "(home_extra_time_goals IS NULL) = (away_extra_time_goals IS NULL)",
            name=op.f("ck_match_revision_extra_time_goals_paired"),
        ),
        sa.CheckConstraint(
            "(home_goals IS NULL) = (away_goals IS NULL)",
            name=op.f("ck_match_revision_regular_goals_paired"),
        ),
        sa.CheckConstraint(
            "(home_penalties IS NULL) = (away_penalties IS NULL)",
            name=op.f("ck_match_revision_penalties_paired"),
        ),
        sa.CheckConstraint(
            "home_extra_time_goals IS NULL OR home_goals IS NOT NULL",
            name=op.f("ck_match_revision_extra_time_requires_regular"),
        ),
        sa.CheckConstraint(
            "home_goals >= 0 AND away_goals >= 0 AND home_extra_time_goals >= 0 AND "
            "away_extra_time_goals >= 0 AND home_penalties >= 0 AND away_penalties >= 0",
            name=op.f("ck_match_revision_goals_non_negative"),
        ),
        sa.CheckConstraint(
            "home_penalties IS NULL OR home_goals IS NOT NULL",
            name=op.f("ck_match_revision_penalties_require_regular"),
        ),
        sa.CheckConstraint("version >= 1", name=op.f("ck_match_revision_version_positive")),
        sa.ForeignKeyConstraint(
            ["dataset_version"],
            ["dataset_release.version"],
            name=op.f("fk_match_revision_dataset_version_dataset_release"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["match_id"],
            ["match.id"],
            name=op.f("fk_match_revision_match_id_match"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["venue_id"],
            ["venue.id"],
            name=op.f("fk_match_revision_venue_id_venue"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_match_revision")),
        sa.UniqueConstraint("id", "match_id", name=op.f("uq_match_revision_id_match_id")),
        sa.UniqueConstraint(
            "match_id", "dataset_version", name=op.f("uq_match_revision_match_id_dataset_version")
        ),
        sa.UniqueConstraint("match_id", "version", name=op.f("uq_match_revision_match_id_version")),
    )
    op.create_index(
        op.f("ix_match_revision_dataset_version"),
        "match_revision",
        ["dataset_version"],
        unique=False,
    )
    # The circular pointer, once match_revision exists; checked at COMMIT because the
    # first revision is inserted after its match.
    op.create_foreign_key(
        "fk_match_current_revision_id_id_match_revision",
        "match",
        "match_revision",
        ["current_revision_id", "id"],
        ["id", "match_id"],
        ondelete="RESTRICT",
        deferrable=True,
        initially="DEFERRED",
    )
    for function in (ROW_IMMUTABLE_FUNCTION, MATCH_GUARD_FUNCTION, CHECK_PROJECTION_FUNCTION):
        op.execute(function)
    for trigger in TRIGGERS:
        op.execute(trigger)


def downgrade() -> None:
    """Drop the triggers, functions, pointer and tables (reverse order)."""
    for trigger, table in TRIGGER_TABLES.items():
        op.execute(f"DROP TRIGGER {trigger} ON {table}")
    for function in FUNCTIONS:
        op.execute(f"DROP FUNCTION {function}()")
    op.drop_constraint(
        "fk_match_current_revision_id_id_match_revision", "match", type_="foreignkey"
    )
    op.drop_index(op.f("ix_match_revision_dataset_version"), table_name="match_revision")
    op.drop_table("match_revision")
    op.drop_index("ix_match_stage_id_round_id", table_name="match")
    op.drop_index("ix_match_sort_on_sort_at_id", table_name="match")
    op.drop_index("ix_match_season_id_sort_on_sort_at_id", table_name="match")
    op.drop_index(op.f("ix_match_home_participation_id"), table_name="match")
    op.drop_index(op.f("ix_match_away_participation_id"), table_name="match")
    op.drop_table("match")
    op.drop_table("dataset_release")
