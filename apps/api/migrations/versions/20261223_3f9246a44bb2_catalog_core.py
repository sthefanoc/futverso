"""catalog core

Creates the catalog tables (competition, ruleset, season, club, club_alias) and the trigger
that makes ruleset rows immutable (ADR-006, ADR-007).

Revision ID: 3f9246a44bb2
Revises: 068eed79570d
Create Date: 2026-12-23 14:24:02.555286+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "3f9246a44bb2"
down_revision: str | Sequence[str] | None = "068eed79570d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# Rejects every UPDATE and DELETE on ruleset (ADR-007). SQLSTATE 23000
# (integrity_constraint_violation) surfaces as sqlalchemy.exc.IntegrityError. TRUNCATE and
# DROP are not row operations and stay available to migrations and administrators; the
# application role will lose those privileges with least-privilege roles.
RULESET_IMMUTABLE_FUNCTION = """
CREATE FUNCTION catalog_ruleset_immutable() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'ruleset rows are immutable'
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$
"""
RULESET_IMMUTABLE_TRIGGER = """
CREATE TRIGGER trg_ruleset_immutable
BEFORE UPDATE OR DELETE ON ruleset
FOR EACH ROW EXECUTE FUNCTION catalog_ruleset_immutable()
"""


def upgrade() -> None:
    """Create the catalog tables and the ruleset immutability trigger."""
    op.create_table(
        "club",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("slug", sa.String(length=80), nullable=False),
        sa.Column("canonical_name", sa.String(length=200), nullable=False),
        sa.Column("country_code", sa.CHAR(length=2), nullable=False),
        sa.Column("state_code", sa.String(length=3), nullable=True),
        sa.Column("founded_date", sa.Date(), nullable=True),
        sa.Column("active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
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
            "btrim(canonical_name) <> ''", name=op.f("ck_club_canonical_name_not_blank")
        ),
        sa.CheckConstraint("country_code ~ '^[A-Z]{2}$'", name=op.f("ck_club_country_code_format")),
        sa.CheckConstraint("slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'", name=op.f("ck_club_slug_format")),
        sa.CheckConstraint(
            "state_code ~ '^[A-Z0-9]{1,3}$'", name=op.f("ck_club_state_code_format")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_club")),
        sa.UniqueConstraint("slug", name=op.f("uq_club_slug")),
    )
    op.create_table(
        "competition",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("slug", sa.String(length=80), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("country_code", sa.CHAR(length=2), nullable=False),
        sa.Column("level", sa.SmallInteger(), nullable=True),
        sa.Column("category", sa.String(length=32), nullable=False),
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
        sa.CheckConstraint("btrim(name) <> ''", name=op.f("ck_competition_name_not_blank")),
        sa.CheckConstraint(
            "category IN ('league', 'cup', 'super_cup', 'state_championship', 'other')",
            name=op.f("ck_competition_category_valid"),
        ),
        sa.CheckConstraint(
            "country_code ~ '^[A-Z]{2}$'", name=op.f("ck_competition_country_code_format")
        ),
        sa.CheckConstraint(
            "slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'", name=op.f("ck_competition_slug_format")
        ),
        sa.CheckConstraint("level >= 1", name=op.f("ck_competition_level_positive")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_competition")),
        sa.UniqueConstraint("slug", name=op.f("uq_competition_slug")),
    )
    op.create_table(
        "club_alias",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("club_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("normalized_name", sa.String(length=200), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=True),
        sa.Column("valid_to", sa.Date(), nullable=True),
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
        sa.CheckConstraint("btrim(name) <> ''", name=op.f("ck_club_alias_name_not_blank")),
        sa.CheckConstraint(
            "btrim(normalized_name) <> ''", name=op.f("ck_club_alias_normalized_name_not_blank")
        ),
        sa.CheckConstraint(
            "valid_from IS NULL OR valid_to IS NULL OR valid_from <= valid_to",
            name=op.f("ck_club_alias_validity_range"),
        ),
        sa.ForeignKeyConstraint(
            ["club_id"], ["club.id"], name=op.f("fk_club_alias_club_id_club"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_club_alias")),
        sa.UniqueConstraint(
            "club_id",
            "normalized_name",
            "valid_from",
            name=op.f("uq_club_alias_club_id_normalized_name_valid_from"),
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(op.f("ix_club_alias_club_id"), "club_alias", ["club_id"], unique=False)
    op.create_index(
        op.f("ix_club_alias_normalized_name"), "club_alias", ["normalized_name"], unique=False
    )
    op.create_table(
        "ruleset",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("competition_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.String(length=64), nullable=False),
        sa.Column("config", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("regulation_uri", sa.String(length=2048), nullable=False),
        sa.Column("checksum", sa.CHAR(length=64), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("checksum ~ '^[0-9a-f]{64}$'", name=op.f("ck_ruleset_checksum_format")),
        sa.CheckConstraint(
            "jsonb_typeof(config) = 'object'", name=op.f("ck_ruleset_config_is_object")
        ),
        sa.CheckConstraint(
            "regulation_uri ~ '^https://'", name=op.f("ck_ruleset_regulation_uri_https")
        ),
        sa.CheckConstraint(
            "version ~ '^[a-z0-9]+([.-][a-z0-9]+)*$'", name=op.f("ck_ruleset_version_format")
        ),
        sa.ForeignKeyConstraint(
            ["competition_id"],
            ["competition.id"],
            name=op.f("fk_ruleset_competition_id_competition"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ruleset")),
        sa.UniqueConstraint(
            "competition_id", "version", name=op.f("uq_ruleset_competition_id_version")
        ),
        sa.UniqueConstraint("id", "competition_id", name=op.f("uq_ruleset_id_competition_id")),
    )
    op.create_table(
        "season",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("competition_id", sa.Uuid(), nullable=False),
        sa.Column("label", sa.String(length=32), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=True),
        sa.Column("end_date", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("ruleset_id", sa.Uuid(), nullable=False),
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
            "label ~ '^[0-9A-Za-z][0-9A-Za-z./-]*$'", name=op.f("ck_season_label_format")
        ),
        sa.CheckConstraint(
            "status IN ('scheduled', 'in_progress', 'completed', 'cancelled')",
            name=op.f("ck_season_status_valid"),
        ),
        sa.CheckConstraint(
            "start_date IS NULL OR end_date IS NULL OR start_date <= end_date",
            name=op.f("ck_season_date_range"),
        ),
        sa.ForeignKeyConstraint(
            ["competition_id"],
            ["competition.id"],
            name=op.f("fk_season_competition_id_competition"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["ruleset_id", "competition_id"],
            ["ruleset.id", "ruleset.competition_id"],
            name="fk_season_ruleset_id_competition_id_ruleset",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_season")),
        sa.UniqueConstraint("competition_id", "label", name=op.f("uq_season_competition_id_label")),
    )
    op.create_index(op.f("ix_season_ruleset_id"), "season", ["ruleset_id"], unique=False)
    op.execute(RULESET_IMMUTABLE_FUNCTION)
    op.execute(RULESET_IMMUTABLE_TRIGGER)


def downgrade() -> None:
    """Drop the trigger and function first, then the tables in dependency order."""
    op.execute("DROP TRIGGER trg_ruleset_immutable ON ruleset")
    op.execute("DROP FUNCTION catalog_ruleset_immutable()")
    op.drop_index(op.f("ix_season_ruleset_id"), table_name="season")
    op.drop_table("season")
    op.drop_table("ruleset")
    op.drop_index(op.f("ix_club_alias_normalized_name"), table_name="club_alias")
    op.drop_index(op.f("ix_club_alias_club_id"), table_name="club_alias")
    op.drop_table("club_alias")
    op.drop_table("competition")
    op.drop_table("club")
