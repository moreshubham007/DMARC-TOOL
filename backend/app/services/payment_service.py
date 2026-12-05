"""Customer checkout: choose, pay for and switch plans through Razorpay.

Model: **prepaid periods**. Each payment buys one period (a month or a year) of a plan,
starting when it is paid. There is no automatic renewal: when the period ends the
customer pays again from the Billing page (see DEVELOPMENT.md for why).

Switching is prorated with one rule, used for upgrades, downgrades and early renewal:

    credit = value of the current period * unused time / period length
    due    = new plan's price (after discount) - credit

and the new period's length is scaled by (amount paid + credit) / price. So a credit
larger than the new price buys a longer first period instead of being lost, and paying
twice by accident extends the period rather than wasting the first payment.

Every amount is an int in the minor unit of the currency paid in, which the customer
chooses for each payment. A credit never crosses currencies (no exchange rates): the
subscription records the currency its period was paid in, and paying in the other one
gives no credit.
"""

import calendar
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.database.models import Discount, Payment, Plan, Subscription
from app.database.models.enums import (
    BillingInterval,
    PaymentStatus,
    PlanStatus,
    SubscriptionStatus,
)
from app.services import billing_service as billing
from app.services import razorpay
from app.services.audit import record_audit
from app.services.errors import NotFoundError, ValidationError

log = logging.getLogger(__name__)

# Razorpay's smallest order (₹1 = 100 paise; we apply the same floor to USD cents).
# A balance below it is waived and simply makes the new period slightly shorter.
MIN_CHARGE_MINOR = 100


@dataclass(frozen=True)
class Quote:
    plan: Plan
    currency: str  # what the customer pays in; every amount below is in it
    discount: Discount | None
    price_minor: int  # one period of the plan, after the discount
    credit_minor: int  # unused time on the current plan
    due_minor: int  # what the customer pays now; 0 = switch without paying


def add_months(moment: datetime, months: int) -> datetime:
    """Same day-of-month `months` later, clamped (31 Jan + 1 month = 28/29 Feb)."""
    years, month_index = divmod(moment.month - 1 + months, 12)
    year, month = moment.year + years, month_index + 1
    day = min(moment.day, calendar.monthrange(year, month)[1])
    return moment.replace(year=year, month=month, day=day)


def period_length(start: datetime, interval: BillingInterval) -> timedelta:
    return add_months(start, 1 if interval == BillingInterval.MONTHLY else 12) - start


def unused_credit(subscription: Subscription | None, currency: str, now: datetime) -> int:
    """Value of the time left on the current paid period, if it was paid in `currency`."""
    if (
        subscription is None
        or subscription.status == SubscriptionStatus.CANCELED
        or not subscription.period_value_minor
        or subscription.period_currency != currency  # no exchange rates
        or subscription.current_period_start is None
        or subscription.current_period_end is None
        or subscription.current_period_end <= now
    ):
        return 0
    total = subscription.current_period_end - subscription.current_period_start
    left = subscription.current_period_end - now
    # Whole seconds keep this integer maths; floor favours neither side by more than a paisa.
    return (
        subscription.period_value_minor
        * (left // timedelta(seconds=1))
        // max(1, total // timedelta(seconds=1))
    )


def quote(
    db: Session,
    organization_id: uuid.UUID,
    plan_id: uuid.UUID,
    currency: str,
    code: str | None,
    *,
    now: datetime | None = None,
) -> Quote:
    now = now or datetime.now(UTC)
    plan = db.get(Plan, plan_id)
    if plan is None or plan.status != PlanStatus.ACTIVE:
        raise NotFoundError("That plan is not available.")
    price, discount = billing.quote(db, plan, currency, code, now=now)
    credit = unused_credit(billing.get_subscription(db, organization_id), currency, now)
    due = max(0, price - credit)
    if due < MIN_CHARGE_MINOR:
        due = 0
    return Quote(plan, currency, discount, price, credit, due)


def _activate(
    db: Session,
    organization_id: uuid.UUID,
    plan: Plan,
    *,
    price_minor: int,
    value_minor: int,
    currency: str,
    discount_id: uuid.UUID | None,
    start: datetime,
    actor_user_id: uuid.UUID | None,
) -> Subscription:
    """Start a new period of `plan` now, worth `value_minor`."""
    subscription = db.scalar(
        select(Subscription)
        .where(Subscription.organization_id == organization_id)
        .with_for_update()
    )
    previous_plan_id = subscription.plan_id if subscription else None
    if subscription is None:
        subscription = Subscription(organization_id=organization_id, plan_id=plan.id)
        db.add(subscription)
    if price_minor == 0:  # a free plan (or a 100% discount): no end, nothing to credit
        end, value = None, None
    else:
        # In whole seconds: timedelta * a large amount would overflow timedelta's range.
        seconds = period_length(start, plan.interval) // timedelta(seconds=1)
        end = start + timedelta(seconds=seconds * value_minor // price_minor)
        value = value_minor
    subscription.plan_id = plan.id
    subscription.status = SubscriptionStatus.ACTIVE
    subscription.current_period_start = start
    subscription.current_period_end = end
    subscription.period_value_minor = value
    subscription.period_currency = currency if value is not None else None
    subscription.discount_id = discount_id
    subscription.note = None
    if discount_id is not None:
        db.execute(
            update(Discount)
            .where(Discount.id == discount_id)
            .values(times_redeemed=Discount.times_redeemed + 1)
        )
    db.flush()
    record_audit(
        db,
        action="billing.plan_changed",
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        target_type="subscription",
        target_id=subscription.id,
        details={
            "plan": plan.slug,
            "previous_plan_id": str(previous_plan_id) if previous_plan_id else None,
            "period_end": end.isoformat() if end else None,
        },
    )
    db.flush()
    return subscription


def checkout(
    db: Session,
    organization_id: uuid.UUID,
    plan_id: uuid.UUID,
    currency: str,
    code: str | None,
    *,
    actor_user_id: uuid.UUID,
) -> tuple[Quote, Payment | None]:
    """Switch now if nothing is due; otherwise create a Razorpay order to pay.
    Returns the payment to complete in the browser, or None if already switched."""
    q = quote(db, organization_id, plan_id, currency, code)
    if q.due_minor == 0:
        _activate(
            db,
            organization_id,
            q.plan,
            price_minor=q.price_minor,
            value_minor=q.credit_minor,
            currency=q.currency,
            discount_id=q.discount.id if q.discount else None,
            start=datetime.now(UTC),
            actor_user_id=actor_user_id,
        )
        return q, None
    razorpay.key_id()  # 503 before anything is created if payments are not set up
    payment_id = uuid.uuid4()
    order_id = razorpay.create_order(
        amount_minor=q.due_minor,
        currency=q.currency,
        receipt=str(payment_id),
        notes={"organization_id": str(organization_id), "plan": q.plan.slug},
    )
    payment = Payment(
        id=payment_id,
        organization_id=organization_id,
        plan_id=q.plan.id,
        discount_id=q.discount.id if q.discount else None,
        created_by_user_id=actor_user_id,
        price_minor=q.price_minor,
        amount_minor=q.due_minor,
        currency=q.currency,
        razorpay_order_id=order_id,
    )
    db.add(payment)
    db.flush()
    return q, payment


def _mark_paid(
    db: Session, payment: Payment, razorpay_payment_id: str, actor_user_id: uuid.UUID | None
) -> None:
    """Idempotent: the browser and the webhook both report the same payment."""
    if payment.status == PaymentStatus.PAID:
        return
    now = datetime.now(UTC)
    plan = db.get(Plan, payment.plan_id)
    if plan is None:  # RESTRICT makes this impossible; fail loudly rather than lose money
        raise NotFoundError("The plan for this payment no longer exists.")
    # Credit is taken now, not at checkout: if the customer paid twice, the second
    # payment sees the first one's period and extends it instead of replacing it.
    credit = unused_credit(
        billing.get_subscription(db, payment.organization_id), payment.currency, now
    )
    payment.status = PaymentStatus.PAID
    payment.paid_at = now
    payment.razorpay_payment_id = razorpay_payment_id
    db.flush()
    _activate(
        db,
        payment.organization_id,
        plan,
        price_minor=payment.price_minor,
        value_minor=payment.amount_minor + credit,
        currency=payment.currency,
        discount_id=payment.discount_id,
        start=now,
        actor_user_id=actor_user_id,
    )
    record_audit(
        db,
        action="billing.payment_received",
        organization_id=payment.organization_id,
        actor_user_id=actor_user_id,
        target_type="payment",
        target_id=payment.id,
        details={
            "amount_minor": payment.amount_minor,
            "currency": payment.currency,
            "razorpay_payment_id": razorpay_payment_id,
        },
    )
    db.flush()


def _locked_payment(db: Session, order_id: str) -> Payment | None:
    return db.scalar(select(Payment).where(Payment.razorpay_order_id == order_id).with_for_update())


def confirm(
    db: Session,
    organization_id: uuid.UUID,
    *,
    order_id: str,
    payment_id: str,
    signature: str,
    actor_user_id: uuid.UUID,
) -> None:
    """The browser's report after Checkout succeeds. Trusted only via the signature."""
    if not razorpay.payment_signature_valid(order_id, payment_id, signature):
        raise ValidationError("The payment could not be verified.")
    payment = _locked_payment(db, order_id)
    if payment is None or payment.organization_id != organization_id:
        raise NotFoundError("Payment not found.")
    _mark_paid(db, payment, payment_id, actor_user_id)


def handle_webhook(db: Session, raw_body: bytes, signature: str | None) -> None:
    """Razorpay's server-to-server report; activates the plan even if the customer
    closed the tab before the browser could confirm."""
    if not razorpay.webhook_signature_valid(raw_body, signature):
        raise ValidationError("Invalid webhook signature.")
    event = json.loads(raw_body)
    name = event.get("event")
    entity = event.get("payload", {}).get("payment", {}).get("entity", {})
    order_id = entity.get("order_id")
    if name not in {"payment.captured", "order.paid", "payment.failed"} or not order_id:
        return
    payment = _locked_payment(db, order_id)
    if payment is None:
        log.info("razorpay webhook for an unknown order %s ignored", order_id)
        return
    if name == "payment.failed":
        if payment.status == PaymentStatus.CREATED:
            payment.status = PaymentStatus.FAILED  # the customer may still retry the order
            db.flush()
        return
    if entity.get("amount") != payment.amount_minor or entity.get("currency") != payment.currency:
        log.error("razorpay webhook amount mismatch for order %s; not activating", order_id)
        return
    _mark_paid(db, payment, str(entity.get("id")), None)
