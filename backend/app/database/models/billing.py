"""Subscription plans, discounts and per-organization subscriptions.

Money is stored as an integer number of the currency's minor unit (paise for INR).
Never floats: 0.1 + 0.2 != 0.3 and a rounding error in a price is a billing dispute.

Plans and discounts are platform-wide (no organization_id): they are the operator's
catalogue, managed only through /platform/billing by a platform admin. A Subscription
is the tenant-owned row that links one organization to one plan.

Currencies are limited to SUPPORTED_CURRENCIES. A plan has a price in one or both, each
set by the operator (no exchange rates), and the customer chooses which to pay in. A
fixed-amount discount carries its own currency and applies only to payments in it:
10000 paise off is not 10000 cents off.

Limits are NULL for "unlimited". A plan with every limit NULL is an unlimited plan,
which is what the seeded internal plan is for.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database.models.base import (
    Base,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    str_enum,
)
from app.database.models.enums import (
    BillingInterval,
    DiscountType,
    PaymentStatus,
    PlanStatus,
    SubscriptionStatus,
)

SUPPORTED_CURRENCIES = ("INR", "USD")
_CURRENCY_SQL = ", ".join(f"'{c}'" for c in SUPPORTED_CURRENCIES)
#: The plan column holding the price in each currency. A new currency needs an entry
#: here, in SUPPORTED_CURRENCIES, and a column with its migration.
PRICE_COLUMNS = {"INR": "price_inr_minor", "USD": "price_usd_minor"}


class Plan(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A purchasable plan in the operator's catalogue."""

    __tablename__ = "plans"
    __table_args__ = (
        CheckConstraint("slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'", name="slug_format"),
        CheckConstraint(
            "price_inr_minor IS NOT NULL OR price_usd_minor IS NOT NULL", name="has_a_price"
        ),
        CheckConstraint(
            "(price_inr_minor IS NULL OR price_inr_minor >= 0)"
            " AND (price_usd_minor IS NULL OR price_usd_minor >= 0)",
            name="prices_non_negative",
        ),
        CheckConstraint("max_domains IS NULL OR max_domains > 0", name="max_domains_positive"),
        CheckConstraint("max_members IS NULL OR max_members > 0", name="max_members_positive"),
        CheckConstraint(
            "max_mailboxes IS NULL OR max_mailboxes > 0", name="max_mailboxes_positive"
        ),
        CheckConstraint(
            "max_ai_summaries_per_month IS NULL OR max_ai_summaries_per_month > 0",
            name="max_ai_summaries_positive",
        ),
        CheckConstraint(
            "max_messages_per_month IS NULL OR max_messages_per_month > 0",
            name="max_messages_positive",
        ),
        CheckConstraint(
            "history_retention_days IS NULL OR history_retention_days > 0",
            name="retention_positive",
        ),
        Index("ix_plans_status_sort_order", "status", "sort_order"),
    )

    slug: Mapped[str] = mapped_column(String(63), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str | None] = mapped_column(Text)
    # The price in each currency's minor unit (paise, cents). NULL = not sold in that
    # currency; 0 = free.
    price_inr_minor: Mapped[int | None]
    price_usd_minor: Mapped[int | None]
    interval: Mapped[BillingInterval] = mapped_column(str_enum(BillingInterval, "interval"))
    status: Mapped[PlanStatus] = mapped_column(
        str_enum(PlanStatus, "plan_status"),
        default=PlanStatus.DRAFT,
        server_default=PlanStatus.DRAFT.value,
    )
    # NULL means unlimited for every limit below.
    max_domains: Mapped[int | None]
    max_members: Mapped[int | None]
    max_mailboxes: Mapped[int | None]  # master inbox: connected mailboxes
    # Master inbox: reply summaries made with Inbox Fairy's AI key each month.
    max_ai_summaries_per_month: Mapped[int | None]
    max_messages_per_month: Mapped[int | None]
    history_retention_days: Mapped[int | None]
    sort_order: Mapped[int] = mapped_column(SmallInteger, default=0, server_default=text("0"))

    @property
    def prices(self) -> dict[str, int]:
        """{currency: price} for each currency the plan is sold in."""
        return {
            currency: price
            for currency, column in PRICE_COLUMNS.items()
            if (price := getattr(self, column)) is not None
        }


class Discount(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A redeemable discount code. Percentage (basis points) or a fixed amount off."""

    __tablename__ = "discounts"
    __table_args__ = (
        CheckConstraint("code = upper(code)", name="code_uppercase"),
        CheckConstraint(
            "(type = 'percentage' AND percent_off_bp IS NOT NULL AND amount_off_minor IS NULL"
            " AND currency IS NULL)"
            " OR (type = 'fixed' AND amount_off_minor IS NOT NULL AND percent_off_bp IS NULL"
            " AND currency IS NOT NULL)",
            name="value_matches_type",
        ),
        CheckConstraint(
            f"currency IS NULL OR currency IN ({_CURRENCY_SQL})", name="currency_supported"
        ),
        CheckConstraint(
            "percent_off_bp IS NULL OR percent_off_bp BETWEEN 1 AND 10000",
            name="percent_in_range",
        ),
        CheckConstraint("amount_off_minor IS NULL OR amount_off_minor > 0", name="amount_positive"),
        CheckConstraint(
            "max_redemptions IS NULL OR max_redemptions > 0", name="max_redemptions_positive"
        ),
        CheckConstraint("times_redeemed >= 0", name="times_redeemed_non_negative"),
    )

    code: Mapped[str] = mapped_column(String(40), unique=True)  # stored uppercase
    description: Mapped[str | None] = mapped_column(Text)
    type: Mapped[DiscountType] = mapped_column(str_enum(DiscountType, "discount_type"))
    percent_off_bp: Mapped[int | None]  # basis points: 1000 = 10%, 10000 = 100%
    amount_off_minor: Mapped[int | None]
    currency: Mapped[str | None] = mapped_column(String(3))  # fixed discounts only
    # NULL plan = valid on any plan.
    plan_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("plans.id", ondelete="CASCADE"))
    max_redemptions: Mapped[int | None]
    times_redeemed: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    expires_at: Mapped[datetime | None]
    is_active: Mapped[bool] = mapped_column(default=True, server_default=text("true"))


class Subscription(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One organization's current plan. At most one row per organization.

    Tenant-owned, but never created by the tenant: a platform admin assigns it (and,
    later, a successful payment will). RESTRICT on plan_id so a plan that is in use
    cannot be deleted out from under a paying customer.
    """

    __tablename__ = "subscriptions"
    __table_args__ = (
        UniqueConstraint("organization_id", name="one_per_organization"),
        Index("ix_subscriptions_plan_id", "plan_id"),
        CheckConstraint(
            f"period_currency IS NULL OR period_currency IN ({_CURRENCY_SQL})",
            name="period_currency_supported",
        ),
        CheckConstraint(
            "(period_value_minor IS NULL) = (period_currency IS NULL)",
            name="period_value_has_currency",
        ),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE")
    )
    plan_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("plans.id", ondelete="RESTRICT"))
    status: Mapped[SubscriptionStatus] = mapped_column(
        str_enum(SubscriptionStatus, "subscription_status"),
        default=SubscriptionStatus.ACTIVE,
        server_default=SubscriptionStatus.ACTIVE.value,
    )
    discount_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("discounts.id", ondelete="SET NULL")
    )
    # NULL = no scheduled end (a free or manually granted plan).
    current_period_end: Mapped[datetime | None]
    current_period_start: Mapped[datetime | None]
    # What the current period was worth (price paid + credit carried over), in the minor
    # unit of period_currency, the currency it was paid in. Unused time is credited from
    # this on a switch paid in the same currency; NULL = no credit (manually assigned or
    # free plans).
    period_value_minor: Mapped[int | None]
    period_currency: Mapped[str | None] = mapped_column(String(3))
    note: Mapped[str | None] = mapped_column(Text)  # why an operator assigned it


class Payment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One Razorpay order for a plan period, and whether it was paid.

    Financial record: never cascade-deleted. plan_id and organization_id are RESTRICT,
    so a plan or organization with payment history cannot be deleted.
    """

    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint("amount_minor >= 100", name="amount_at_least_minimum"),
        CheckConstraint("price_minor > 0", name="price_positive"),
        CheckConstraint(f"currency IN ({_CURRENCY_SQL})", name="currency_supported"),
        CheckConstraint(
            "(status = 'paid') = (paid_at IS NOT NULL AND razorpay_payment_id IS NOT NULL)",
            name="paid_has_payment",
        ),
        Index("ix_payments_organization_id_created_at", "organization_id", "created_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT")
    )
    plan_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("plans.id", ondelete="RESTRICT"))
    discount_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("discounts.id", ondelete="SET NULL")
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # One period of the plan after any discount. The amount charged is this minus the
    # credit for unused time on the previous plan.
    price_minor: Mapped[int]
    amount_minor: Mapped[int]  # what Razorpay charges
    currency: Mapped[str] = mapped_column(String(3))
    status: Mapped[PaymentStatus] = mapped_column(
        str_enum(PaymentStatus, "payment_status"),
        default=PaymentStatus.CREATED,
        server_default=PaymentStatus.CREATED.value,
    )
    razorpay_order_id: Mapped[str] = mapped_column(String(64), unique=True)
    razorpay_payment_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    paid_at: Mapped[datetime | None]
