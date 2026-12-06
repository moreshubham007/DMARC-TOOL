"""plan price per currency and period currency

A plan now has a price in INR and/or USD, and the customer chooses which to pay in, so
the subscription records the currency its paid period is in.

Revision ID: f0c79c4b3e38
Revises: 2fb7a6911fa1
Create Date: 2026-12-05 20:53:10.259278

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f0c79c4b3e38"
down_revision: str | Sequence[str] | None = "2fb7a6911fa1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PRICES_NON_NEGATIVE = (
    "(price_inr_minor IS NULL OR price_inr_minor >= 0)"
    " AND (price_usd_minor IS NULL OR price_usd_minor >= 0)"
)


def upgrade() -> None:
    op.add_column("plans", sa.Column("price_inr_minor", sa.Integer(), nullable=True))
    op.add_column("plans", sa.Column("price_usd_minor", sa.Integer(), nullable=True))
    op.execute("UPDATE plans SET price_inr_minor = price_minor WHERE currency = 'INR'")
    op.execute("UPDATE plans SET price_usd_minor = price_minor WHERE currency = 'USD'")
    # Free is free in every currency, so a free plan shows whichever one a customer picks.
    op.execute("UPDATE plans SET price_inr_minor = 0, price_usd_minor = 0 WHERE price_minor = 0")

    op.add_column("subscriptions", sa.Column("period_currency", sa.String(length=3), nullable=True))
    # Until now a period could only be paid in its plan's one currency.
    op.execute(
        "UPDATE subscriptions SET period_currency = plans.currency FROM plans"
        " WHERE plans.id = subscriptions.plan_id AND subscriptions.period_value_minor IS NOT NULL"
    )

    op.drop_constraint(op.f("ck_plans_currency_supported"), "plans", type_="check")
    op.drop_constraint(op.f("ck_plans_price_non_negative"), "plans", type_="check")
    op.drop_column("plans", "currency")
    op.drop_column("plans", "price_minor")
    op.create_check_constraint(
        op.f("ck_plans_has_a_price"),
        "plans",
        "price_inr_minor IS NOT NULL OR price_usd_minor IS NOT NULL",
    )
    op.create_check_constraint(op.f("ck_plans_prices_non_negative"), "plans", PRICES_NON_NEGATIVE)
    op.create_check_constraint(
        op.f("ck_subscriptions_period_currency_supported"),
        "subscriptions",
        "period_currency IS NULL OR period_currency IN ('INR', 'USD')",
    )
    op.create_check_constraint(
        op.f("ck_subscriptions_period_value_has_currency"),
        "subscriptions",
        "(period_value_minor IS NULL) = (period_currency IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_subscriptions_period_value_has_currency"), "subscriptions", type_="check"
    )
    op.drop_constraint(
        op.f("ck_subscriptions_period_currency_supported"), "subscriptions", type_="check"
    )
    op.drop_column("subscriptions", "period_currency")

    op.drop_constraint(op.f("ck_plans_prices_non_negative"), "plans", type_="check")
    op.drop_constraint(op.f("ck_plans_has_a_price"), "plans", type_="check")
    op.add_column("plans", sa.Column("price_minor", sa.Integer(), nullable=True))
    op.add_column(
        "plans",
        sa.Column("currency", sa.String(length=3), server_default="INR", nullable=False),
    )
    # Back to one currency per plan: the INR price where there is one. A plan sold in
    # both loses its USD price.
    op.execute(
        "UPDATE plans SET price_minor = COALESCE(price_inr_minor, price_usd_minor),"
        " currency = CASE WHEN price_inr_minor IS NULL THEN 'USD' ELSE 'INR' END"
    )
    op.alter_column("plans", "price_minor", nullable=False)
    op.create_check_constraint(op.f("ck_plans_price_non_negative"), "plans", "price_minor >= 0")
    op.create_check_constraint(
        op.f("ck_plans_currency_supported"), "plans", "currency IN ('INR', 'USD')"
    )
    op.drop_column("plans", "price_usd_minor")
    op.drop_column("plans", "price_inr_minor")
