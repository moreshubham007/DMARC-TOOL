"""organization trial end

Revision ID: 7c3e9a1d5b20
Revises: 2220ba4ff3b7
Create Date: 2026-12-07 15:30:00.000000

New organizations get an unlimited 14-day trial. Every organization that exists when
this runs gets a fresh 14 days from now, rather than a trial that ended long ago.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "7c3e9a1d5b20"
down_revision: str | Sequence[str] | None = "2220ba4ff3b7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The server default fills existing rows too, giving each a fresh trial.
    op.add_column(
        "organizations",
        sa.Column(
            "trial_ends_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now() + interval '14 days'"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("organizations", "trial_ends_at")
