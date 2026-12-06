"""store raw pass flags on dmarc records

Revision ID: 2220ba4ff3b7
Revises: 6bf790421a7c
Create Date: 2026-12-06 10:05:12.654409

The analytics counted raw DKIM/SPF passes with a per-record EXISTS on auth_results, which
was ~90% of the dashboard's database time. The flags are now stored on the record at parse
time; existing records are backfilled from their auth_results here.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "2220ba4ff3b7"
down_revision: str | Sequence[str] | None = "6bf790421a7c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for column in ("dkim_raw_pass", "spf_raw_pass"):
        op.add_column(
            "dmarc_records",
            sa.Column(column, sa.Boolean(), server_default=sa.false(), nullable=False),
        )
    op.execute(
        """
        UPDATE dmarc_records AS r
        SET dkim_raw_pass = p.dkim, spf_raw_pass = p.spf
        FROM (
            SELECT organization_id, record_id,
                   bool_or(method = 'dkim') AS dkim,
                   bool_or(method = 'spf') AS spf
            FROM auth_results
            WHERE result = 'pass'
            GROUP BY organization_id, record_id
        ) AS p
        WHERE r.organization_id = p.organization_id AND r.id = p.record_id
        """
    )


def downgrade() -> None:
    op.drop_column("dmarc_records", "spf_raw_pass")
    op.drop_column("dmarc_records", "dkim_raw_pass")
