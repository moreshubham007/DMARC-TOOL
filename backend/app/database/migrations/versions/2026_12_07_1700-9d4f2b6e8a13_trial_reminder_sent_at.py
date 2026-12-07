"""trial reminder sent at

Revision ID: 9d4f2b6e8a13
Revises: 7c3e9a1d5b20
Create Date: 2026-12-07 17:00:00.000000

Records when the owners were emailed that the trial is ending, so it is sent once.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "9d4f2b6e8a13"
down_revision: str | Sequence[str] | None = "7c3e9a1d5b20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "organizations",
        sa.Column("trial_reminder_sent_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("organizations", "trial_reminder_sent_at")
