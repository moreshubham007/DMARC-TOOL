"""plan and discount currency: INR or USD; fixed discounts carry their own currency

Revision ID: 5c1e7a9b2d40
Revises: 93674ce1f71e
Create Date: 2026-12-05 19:30:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5c1e7a9b2d40"
down_revision: str | Sequence[str] | None = "93674ce1f71e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_VALUE_CHECK = (
    "(type = 'percentage' AND percent_off_bp IS NOT NULL AND amount_off_minor IS NULL)"
    " OR (type = 'fixed' AND amount_off_minor IS NOT NULL AND percent_off_bp IS NULL)"
)
NEW_VALUE_CHECK = (
    "(type = 'percentage' AND percent_off_bp IS NOT NULL AND amount_off_minor IS NULL"
    " AND currency IS NULL)"
    " OR (type = 'fixed' AND amount_off_minor IS NOT NULL AND percent_off_bp IS NULL"
    " AND currency IS NOT NULL)"
)


def upgrade() -> None:
    op.create_check_constraint(
        op.f("ck_plans_currency_supported"), "plans", "currency IN ('INR', 'USD')"
    )
    op.add_column("discounts", sa.Column("currency", sa.String(length=3), nullable=True))
    # Every fixed discount so far was entered in rupees: INR was the only currency.
    op.execute("UPDATE discounts SET currency = 'INR' WHERE type = 'fixed'")
    op.drop_constraint(op.f("ck_discounts_value_matches_type"), "discounts", type_="check")
    op.create_check_constraint(
        op.f("ck_discounts_value_matches_type"), "discounts", NEW_VALUE_CHECK
    )
    op.create_check_constraint(
        op.f("ck_discounts_currency_supported"),
        "discounts",
        "currency IS NULL OR currency IN ('INR', 'USD')",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_discounts_currency_supported"), "discounts", type_="check")
    op.drop_constraint(op.f("ck_discounts_value_matches_type"), "discounts", type_="check")
    op.create_check_constraint(
        op.f("ck_discounts_value_matches_type"), "discounts", OLD_VALUE_CHECK
    )
    op.drop_column("discounts", "currency")
    op.drop_constraint(op.f("ck_plans_currency_supported"), "plans", type_="check")
