"""ingestion attempts and job dispatch tracking

- email_ingestion.attempts: retry counter for failed message processing
- email_ingestion.status: new value 'duplicate'
- processing_jobs.dispatched_at: when the job was handed to the queue

The CHECK constraint changes are hand-written: autogenerate does not detect them.

Revision ID: 54d75095a70f
Revises: a4a5646ac91c
Create Date: 2026-12-04 07:00:43.868329

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "54d75095a70f"
down_revision: str | Sequence[str] | None = "a4a5646ac91c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATUS_OLD = ("received", "unmatched", "quarantined", "extracted", "rejected", "failed")
_STATUS_NEW = (
    "received",
    "unmatched",
    "quarantined",
    "extracted",
    "duplicate",
    "rejected",
    "failed",
)


def _status_check(values: tuple[str, ...]) -> str:
    return "status IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def upgrade() -> None:
    op.add_column(
        "email_ingestion",
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_email_ingestion_attempts_non_negative"), "email_ingestion", "attempts >= 0"
    )
    op.drop_constraint(op.f("ck_email_ingestion_status"), "email_ingestion", type_="check")
    op.create_check_constraint(
        op.f("ck_email_ingestion_status"), "email_ingestion", _status_check(_STATUS_NEW)
    )
    op.add_column(
        "processing_jobs", sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("processing_jobs", "dispatched_at")
    op.execute(
        "UPDATE email_ingestion SET status = 'rejected', error_code = 'duplicate_message' "
        "WHERE status = 'duplicate'"
    )
    op.drop_constraint(op.f("ck_email_ingestion_status"), "email_ingestion", type_="check")
    op.create_check_constraint(
        op.f("ck_email_ingestion_status"), "email_ingestion", _status_check(_STATUS_OLD)
    )
    op.drop_constraint(
        op.f("ck_email_ingestion_attempts_non_negative"), "email_ingestion", type_="check"
    )
    op.drop_column("email_ingestion", "attempts")
