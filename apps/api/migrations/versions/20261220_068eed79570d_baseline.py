"""baseline

Empty baseline revision: it creates no tables and only establishes ``alembic_version``.

Revision ID: 068eed79570d
Revises:
Create Date: 2026-12-20 23:53:14.542266+00:00

"""

from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "068eed79570d"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
