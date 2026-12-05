"""Billing API schemas.

Money crosses the API as `price_minor`: an integer in the currency's minor unit
(paise). The frontend formats it; nothing here is a float.
"""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.database.models.enums import (
    BillingInterval,
    DiscountType,
    PlanStatus,
    SubscriptionStatus,
)

Currency = Literal["INR", "USD"]  # mirrors models.billing.SUPPORTED_CURRENCIES


class PlanOut(BaseModel):
    id: uuid.UUID
    slug: str
    name: str
    description: str | None
    price_minor: int
    currency: str
    interval: BillingInterval
    status: PlanStatus
    max_domains: int | None
    max_members: int | None
    max_messages_per_month: int | None
    history_retention_days: int | None
    sort_order: int
    subscriber_count: int


class CreatePlanRequest(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    price_minor: int = Field(ge=0)
    currency: Currency = "INR"
    interval: BillingInterval
    status: PlanStatus = PlanStatus.DRAFT
    max_domains: int | None = Field(default=None, gt=0)
    max_members: int | None = Field(default=None, gt=0)
    max_messages_per_month: int | None = Field(default=None, gt=0)
    history_retention_days: int | None = Field(default=None, gt=0)
    sort_order: int = Field(default=0, ge=0, le=1000)


class UpdatePlanRequest(BaseModel):
    """Every field optional. A limit sent as null means unlimited; omit it to keep it."""

    name: str | None = Field(default=None, min_length=2, max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    price_minor: int | None = Field(default=None, ge=0)
    currency: Currency | None = None
    interval: BillingInterval | None = None
    status: PlanStatus | None = None
    max_domains: int | None = Field(default=None, gt=0)
    max_members: int | None = Field(default=None, gt=0)
    max_messages_per_month: int | None = Field(default=None, gt=0)
    history_retention_days: int | None = Field(default=None, gt=0)
    sort_order: int | None = Field(default=None, ge=0, le=1000)


class DiscountOut(BaseModel):
    id: uuid.UUID
    code: str
    description: str | None
    type: DiscountType
    percent_off_bp: int | None
    amount_off_minor: int | None
    currency: str | None  # set for fixed discounts only
    plan_id: uuid.UUID | None
    max_redemptions: int | None
    times_redeemed: int
    expires_at: datetime | None
    is_active: bool


class CreateDiscountRequest(BaseModel):
    code: str = Field(min_length=3, max_length=40)
    description: str | None = Field(default=None, max_length=2000)
    type: DiscountType
    percent_off_bp: int | None = Field(default=None, ge=1, le=10000)
    amount_off_minor: int | None = Field(default=None, gt=0)
    # Fixed discounts: the amount's currency. Omit it to take the chosen plan's.
    currency: Currency | None = None
    plan_id: uuid.UUID | None = None
    max_redemptions: int | None = Field(default=None, gt=0)
    expires_at: datetime | None = None


class UpdateDiscountRequest(BaseModel):
    """Every field optional; omit one to keep it. A new code, type, value, currency or plan
    is checked with the same rules as creating a discount."""

    code: str | None = Field(default=None, min_length=3, max_length=40)
    description: str | None = Field(default=None, max_length=2000)
    type: DiscountType | None = None
    percent_off_bp: int | None = Field(default=None, ge=1, le=10000)
    amount_off_minor: int | None = Field(default=None, gt=0)
    currency: Currency | None = None
    plan_id: uuid.UUID | None = None
    max_redemptions: int | None = Field(default=None, gt=0)
    expires_at: datetime | None = None
    is_active: bool | None = None


class AssignPlanRequest(BaseModel):
    plan_id: uuid.UUID
    status: SubscriptionStatus = SubscriptionStatus.ACTIVE
    current_period_end: datetime | None = None
    note: str | None = Field(default=None, max_length=2000)


class PlanUsage(BaseModel):
    """What the organization uses now, against what its plan allows (null = unlimited)."""

    domains_used: int
    domains_limit: int | None
    members_used: int
    members_limit: int | None
    max_messages_per_month: int | None
    history_retention_days: int | None


class SubscriptionOut(BaseModel):
    plan: PlanOut | None  # null on the implicit free tier
    status: SubscriptionStatus | None
    current_period_end: datetime | None
    usage: PlanUsage


# --------------------------------------------------------------------------- checkout


class QuoteOut(BaseModel):
    """What switching to a plan costs now. Amounts in the plan currency's minor unit."""

    plan_id: uuid.UUID
    plan_name: str
    currency: str
    price_minor: int  # one period, after the discount
    credit_minor: int  # unused time on the current plan
    due_minor: int  # charged now; 0 means the switch needs no payment
    discount_code: str | None


class CheckoutRequest(BaseModel):
    plan_id: uuid.UUID
    discount_code: str | None = Field(default=None, max_length=40)


class RazorpayOrderOut(BaseModel):
    """Everything the browser's Razorpay Checkout needs. key_id is the public key."""

    key_id: str
    order_id: str
    amount_minor: int
    currency: str


class CheckoutOut(BaseModel):
    status: Literal["switched", "payment_required"]
    quote: QuoteOut
    order: RazorpayOrderOut | None  # set when status is payment_required


class ConfirmPaymentRequest(BaseModel):
    razorpay_order_id: str = Field(max_length=64)
    razorpay_payment_id: str = Field(max_length=64)
    razorpay_signature: str = Field(max_length=128)
