"""competition structure

Creates the competition structure of a season: venue, participation, stage (with an
optional ruleset override), stage_membership (groups as ``group_code``) and round
(ADR-017). Adds ``UNIQUE (id, competition_id)`` on season as the target of the stage's
composite foreign key.

Revision ID: 4270b90f978f
Revises: 3f9246a44bb2
Create Date: 2026-12-23 15:13:03.937569+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "4270b90f978f"
down_revision: str | Sequence[str] | None = "3f9246a44bb2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the competition structure tables."""
    # First: the target of fk_stage_season_id_competition_id_season.
    op.create_unique_constraint(
        op.f("uq_season_id_competition_id"), "season", ["id", "competition_id"]
    )
    op.create_table(
        "venue",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("slug", sa.String(length=80), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("city", sa.String(length=120), nullable=True),
        sa.Column("state_code", sa.String(length=3), nullable=True),
        sa.Column("country_code", sa.CHAR(length=2), nullable=False),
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
        sa.CheckConstraint("btrim(name) <> ''", name=op.f("ck_venue_name_not_blank")),
        sa.CheckConstraint(
            "city IS NULL OR btrim(city) <> ''", name=op.f("ck_venue_city_not_blank")
        ),
        sa.CheckConstraint(
            "country_code ~ '^[A-Z]{2}$'", name=op.f("ck_venue_country_code_format")
        ),
        sa.CheckConstraint("slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'", name=op.f("ck_venue_slug_format")),
        sa.CheckConstraint(
            "state_code ~ '^[A-Z0-9]{1,3}$'", name=op.f("ck_venue_state_code_format")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_venue")),
        sa.UniqueConstraint("slug", name=op.f("uq_venue_slug")),
    )
    op.create_table(
        "participation",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("season_id", sa.Uuid(), nullable=False),
        sa.Column("club_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status", sa.String(length=16), server_default=sa.text("'active'"), nullable=False
        ),
        sa.Column("left_on", sa.Date(), nullable=True),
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
            "status <> 'active' OR left_on IS NULL",
            name=op.f("ck_participation_left_on_only_when_inactive"),
        ),
        sa.CheckConstraint(
            "status IN ('active', 'withdrawn', 'excluded')",
            name=op.f("ck_participation_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["club_id"],
            ["club.id"],
            name=op.f("fk_participation_club_id_club"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["season_id"],
            ["season.id"],
            name=op.f("fk_participation_season_id_season"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_participation")),
        sa.UniqueConstraint("id", "season_id", name=op.f("uq_participation_id_season_id")),
        sa.UniqueConstraint(
            "season_id", "club_id", name=op.f("uq_participation_season_id_club_id")
        ),
    )
    op.create_index(op.f("ix_participation_club_id"), "participation", ["club_id"], unique=False)
    op.create_table(
        "stage",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("season_id", sa.Uuid(), nullable=False),
        sa.Column("competition_id", sa.Uuid(), nullable=False),
        sa.Column("slug", sa.String(length=80), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("type", sa.String(length=16), nullable=False),
        sa.Column("sequence", sa.SmallInteger(), nullable=False),
        sa.Column("ruleset_id", sa.Uuid(), nullable=True),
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
        sa.CheckConstraint("btrim(name) <> ''", name=op.f("ck_stage_name_not_blank")),
        sa.CheckConstraint("slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'", name=op.f("ck_stage_slug_format")),
        sa.CheckConstraint(
            "type IN ('league', 'group', 'knockout', 'playoff')", name=op.f("ck_stage_type_valid")
        ),
        sa.CheckConstraint("sequence >= 1", name=op.f("ck_stage_sequence_positive")),
        sa.ForeignKeyConstraint(
            ["ruleset_id", "competition_id"],
            ["ruleset.id", "ruleset.competition_id"],
            name="fk_stage_ruleset_id_competition_id_ruleset",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["season_id", "competition_id"],
            ["season.id", "season.competition_id"],
            name="fk_stage_season_id_competition_id_season",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stage")),
        sa.UniqueConstraint("id", "season_id", name=op.f("uq_stage_id_season_id")),
        sa.UniqueConstraint("season_id", "sequence", name=op.f("uq_stage_season_id_sequence")),
        sa.UniqueConstraint("season_id", "slug", name=op.f("uq_stage_season_id_slug")),
    )
    op.create_index(op.f("ix_stage_ruleset_id"), "stage", ["ruleset_id"], unique=False)
    op.create_table(
        "round",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("stage_id", sa.Uuid(), nullable=False),
        sa.Column("sequence", sa.SmallInteger(), nullable=False),
        sa.Column("number", sa.SmallInteger(), nullable=True),
        sa.Column("label", sa.String(length=80), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=True),
        sa.Column("end_date", sa.Date(), nullable=True),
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
        sa.CheckConstraint("btrim(label) <> ''", name=op.f("ck_round_label_not_blank")),
        sa.CheckConstraint("number >= 1", name=op.f("ck_round_number_positive")),
        sa.CheckConstraint("sequence >= 1", name=op.f("ck_round_sequence_positive")),
        sa.CheckConstraint(
            "start_date IS NULL OR end_date IS NULL OR start_date <= end_date",
            name=op.f("ck_round_date_range"),
        ),
        sa.ForeignKeyConstraint(
            ["stage_id"], ["stage.id"], name=op.f("fk_round_stage_id_stage"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_round")),
        sa.UniqueConstraint("id", "stage_id", name=op.f("uq_round_id_stage_id")),
        sa.UniqueConstraint("stage_id", "number", name=op.f("uq_round_stage_id_number")),
        sa.UniqueConstraint("stage_id", "sequence", name=op.f("uq_round_stage_id_sequence")),
    )
    op.create_table(
        "stage_membership",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("stage_id", sa.Uuid(), nullable=False),
        sa.Column("season_id", sa.Uuid(), nullable=False),
        sa.Column("participation_id", sa.Uuid(), nullable=False),
        sa.Column("group_code", sa.String(length=8), nullable=True),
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
            "group_code ~ '^[A-Z0-9]{1,8}$'", name=op.f("ck_stage_membership_group_code_format")
        ),
        sa.ForeignKeyConstraint(
            ["participation_id", "season_id"],
            ["participation.id", "participation.season_id"],
            name="fk_stage_membership_participation_id_season_id_participation",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["stage_id", "season_id"],
            ["stage.id", "stage.season_id"],
            name="fk_stage_membership_stage_id_season_id_stage",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stage_membership")),
        sa.UniqueConstraint(
            "stage_id",
            "participation_id",
            name=op.f("uq_stage_membership_stage_id_participation_id"),
        ),
    )
    op.create_index(
        op.f("ix_stage_membership_participation_id"),
        "stage_membership",
        ["participation_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop the competition structure tables, then the season unique constraint."""
    op.drop_index(op.f("ix_stage_membership_participation_id"), table_name="stage_membership")
    op.drop_table("stage_membership")
    op.drop_table("round")
    op.drop_index(op.f("ix_stage_ruleset_id"), table_name="stage")
    op.drop_table("stage")
    op.drop_index(op.f("ix_participation_club_id"), table_name="participation")
    op.drop_table("participation")
    op.drop_table("venue")
    op.drop_constraint(op.f("uq_season_id_competition_id"), "season", type_="unique")
