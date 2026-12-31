"""users time zone

Revision ID: 3b7e9d2c5a14
Revises: 1717968b4b03
Create Date: 2026-12-31 15:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "3b7e9d2c5a14"
down_revision: str | Sequence[str] | None = "1717968b4b03"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("users", sa.Column("time_zone", sa.String(length=64), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("users", "time_zone")
