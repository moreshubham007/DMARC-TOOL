"""Plans, discounts and subscriptions.

Two audiences, deliberately separated:
- Catalogue management (create/update/delete plans and discounts, assign a subscription)
  is platform-wide and reached only through app.api.deps.PlatformAdmin, like
  platform_admin_service. Nothing here is scoped by organization_id for those calls.
- `limits_for` / `enforce_*` are called from tenant request paths and take the
  organization whose limit is being checked.

Money is integer minor units (paise). Every amount arrives and leaves as an int;
there is no float anywhere in this module.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database.models import (
    Discount,
    Domain,
    InboxAccount,
    Organization,
    OrganizationMember,
    Payment,
    Plan,
    Subscription,
    User,
)
from app.database.models.billing import PRICE_COLUMNS
from app.database.models.enums import (
    BillingInterval,
    DiscountType,
    MemberRole,
    OrganizationStatus,
    PlanStatus,
    SubscriptionStatus,
)
from app.services.audit import record_audit
from app.services.email import OutgoingEmail, trial_ending_email
from app.services.errors import ConflictError, NotFoundError, ValidationError

# An organization with no subscription row is unlimited until Organization.trial_ends_at
# (14 days after it was created), except for AI summaries (TRIAL), then gets the free tier
# below. A canceled subscription,
# or a paid one whose period ended more than EXPIRY_GRACE_DAYS ago, also falls back to it.
# Organizations owned by a platform admin are never limited.
# Every enforcement path reads these through limits_for().
EXPIRY_GRACE_DAYS = 3
TRIAL_REMINDER_DAYS = 3  # owners are emailed this many days before the trial ends
DEFAULT_MAX_DOMAINS: int | None = 1
DEFAULT_MAX_MEMBERS: int | None = 1
DEFAULT_MAX_MAILBOXES: int | None = 1
# AI reply summaries with Inbox Fairy's key, per month. The trial is capped too: each
# one costs us money.
DEFAULT_MAX_AI_SUMMARIES: int | None = 100
TRIAL_MAX_AI_SUMMARIES = 1000
DEFAULT_MAX_MESSAGES_PER_MONTH: int | None = None
DEFAULT_HISTORY_RETENTION_DAYS: int | None = None


@dataclass(frozen=True)
class PlanLimits:
    """The effective limits for one organization. None means unlimited."""

    max_domains: int | None
    max_members: int | None
    max_mailboxes: int | None
    max_ai_summaries_per_month: int | None
    max_messages_per_month: int | None
    history_retention_days: int | None
    plan_name: str | None  # None when on the implicit free tier


FREE_TIER = PlanLimits(
    max_domains=DEFAULT_MAX_DOMAINS,
    max_members=DEFAULT_MAX_MEMBERS,
    max_mailboxes=DEFAULT_MAX_MAILBOXES,
    max_ai_summaries_per_month=DEFAULT_MAX_AI_SUMMARIES,
    max_messages_per_month=DEFAULT_MAX_MESSAGES_PER_MONTH,
    history_retention_days=DEFAULT_HISTORY_RETENTION_DAYS,
    plan_name=None,
)
"""Limits for an organization past its trial with no (or a canceled/expired) subscription."""

UNLIMITED = PlanLimits(
    max_domains=None,
    max_members=None,
    max_mailboxes=None,
    max_ai_summaries_per_month=None,
    max_messages_per_month=None,
    history_retention_days=None,
    plan_name=None,
)
"""Limits for organizations owned by a platform admin."""

TRIAL = replace(UNLIMITED, max_ai_summaries_per_month=TRIAL_MAX_AI_SUMMARIES)
"""Limits during the trial."""


# --------------------------------------------------------------------------- helpers


def _slugify(name: str) -> str:
    import re

    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:63].strip("-")
    return base or "plan"


def validate_plan_name(name: str) -> str:
    cleaned = " ".join(name.split())
    if not 2 <= len(cleaned) <= 100:
        raise ValidationError("Plan name must be 2 to 100 characters.")
    return cleaned


def normalize_code(code: str) -> str:
    cleaned = code.strip().upper()
    if not 3 <= len(cleaned) <= 40 or not cleaned.replace("-", "").replace("_", "").isalnum():
        raise ValidationError(
            "A discount code is 3 to 40 characters: letters, digits, hyphen or underscore."
        )
    return cleaned


# --------------------------------------------------------------------------- plans


# A cancelled subscription only remembers its plan: its organization is on the free tier.
ON_PLAN = Subscription.status != SubscriptionStatus.CANCELED


def subscriber_count(db: Session, plan_id: uuid.UUID) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(Subscription)
            .where(Subscription.plan_id == plan_id, ON_PLAN)
        )
        or 0
    )


def list_plans(db: Session, *, include_hidden: bool = False) -> list[tuple[Plan, int]]:
    """Plans with their subscriber count. Customers see active plans only."""
    counts = (
        select(Subscription.plan_id, func.count().label("n"))
        .where(ON_PLAN)
        .group_by(Subscription.plan_id)
        .subquery()
    )
    stmt = (
        select(Plan, func.coalesce(counts.c.n, 0))
        .outerjoin(counts, counts.c.plan_id == Plan.id)
        .order_by(Plan.sort_order, Plan.price_inr_minor, Plan.price_usd_minor, Plan.name)
    )
    if not include_hidden:
        stmt = stmt.where(Plan.status == PlanStatus.ACTIVE)
    return [(plan, int(n)) for plan, n in db.execute(stmt).all()]


def get_plan(db: Session, plan_id: uuid.UUID) -> Plan:
    plan = db.get(Plan, plan_id)
    if plan is None:
        raise NotFoundError("Plan not found.")
    return plan


def create_plan(
    db: Session,
    *,
    name: str,
    prices: dict[str, int],
    interval: BillingInterval,
    actor: User,
    description: str | None = None,
    status: PlanStatus = PlanStatus.DRAFT,
    max_domains: int | None = None,
    max_members: int | None = None,
    max_mailboxes: int | None = None,
    max_ai_summaries_per_month: int | None = None,
    max_messages_per_month: int | None = None,
    history_retention_days: int | None = None,
    sort_order: int = 0,
) -> Plan:
    plan = Plan(
        name=validate_plan_name(name),
        slug=_unique_slug(db, name),
        description=description,
        **_price_columns(prices),
        interval=interval,
        status=status,
        max_domains=max_domains,
        max_members=max_members,
        max_mailboxes=max_mailboxes,
        max_ai_summaries_per_month=max_ai_summaries_per_month,
        max_messages_per_month=max_messages_per_month,
        history_retention_days=history_retention_days,
        sort_order=sort_order,
    )
    db.add(plan)
    db.flush()
    record_audit(
        db,
        action="platform.plan_created",
        organization_id=None,
        actor_user_id=actor.id,
        target_type="plan",
        target_id=plan.id,
        details={"slug": plan.slug, "prices": prices},
    )
    db.flush()
    return plan


# Razorpay will not take an order below 100 minor units (₹1), so a paid price must be
# at least that. 0 is free.
MIN_PAID_PRICE_MINOR = 100


def _price_columns(prices: dict[str, int]) -> dict[str, int | None]:
    """Validated prices as plan columns. A currency left out is not sold (NULL)."""
    if not prices:
        raise ValidationError("A plan needs a price in at least one currency.")
    if unknown := set(prices) - set(PRICE_COLUMNS):
        raise ValidationError(f"Unsupported currency: {', '.join(sorted(unknown))}.")
    if any(price != 0 and price < MIN_PAID_PRICE_MINOR for price in prices.values()):
        raise ValidationError("A price is either free (0) or at least 1.00.")
    return {column: prices.get(currency) for currency, column in PRICE_COLUMNS.items()}


def _unique_slug(db: Session, name: str) -> str:
    import secrets

    base = _slugify(name)
    slug = base
    while db.scalar(select(Plan.id).where(Plan.slug == slug)) is not None:
        slug = f"{base}-{secrets.token_hex(3)}"
    return slug


#: Fields update_plan may set. "limit" fields accept None, meaning unlimited, so they
#: are distinguished from "not supplied" by the caller passing UNSET.
UNSET: object = object()


def update_plan(
    db: Session,
    plan_id: uuid.UUID,
    *,
    actor: User,
    name: str | None = None,
    description: str | None | object = UNSET,
    prices: dict[str, int] | None = None,
    interval: BillingInterval | None = None,
    status: PlanStatus | None = None,
    max_domains: int | None | object = UNSET,
    max_members: int | None | object = UNSET,
    max_mailboxes: int | None | object = UNSET,
    max_ai_summaries_per_month: int | None | object = UNSET,
    max_messages_per_month: int | None | object = UNSET,
    history_retention_days: int | None | object = UNSET,
    sort_order: int | None = None,
) -> Plan:
    """Update only the fields given. Price changes do not retroactively alter what an
    existing subscriber was charged; they apply from the next payment."""
    plan = get_plan(db, plan_id)
    # A pending payment buys a period of the plan's interval when it lands: changing the
    # interval under customers would sell a year for the price of a month.
    if interval not in (None, plan.interval):
        in_use = db.scalar(
            select(Subscription.id).where(Subscription.plan_id == plan.id, ON_PLAN).limit(1)
        ) or db.scalar(select(Payment.id).where(Payment.plan_id == plan.id).limit(1))
        if in_use:
            raise ConflictError(
                "Customers are on this plan or have paid for it, so its billing interval "
                "cannot change. Create a new plan instead."
            )
    updates: dict[str, object] = {}
    if name is not None:
        updates["name"] = validate_plan_name(name)
    if prices is not None:
        updates.update(_price_columns(prices))
    if interval is not None:
        updates["interval"] = interval
    if status is not None:
        updates["status"] = status
    if sort_order is not None:
        updates["sort_order"] = sort_order
    for key, value in (
        ("description", description),
        ("max_domains", max_domains),
        ("max_members", max_members),
        ("max_mailboxes", max_mailboxes),
        ("max_ai_summaries_per_month", max_ai_summaries_per_month),
        ("max_messages_per_month", max_messages_per_month),
        ("history_retention_days", history_retention_days),
    ):
        if value is not UNSET:
            updates[key] = value
    changed = []
    for key, value in updates.items():
        if getattr(plan, key) != value:
            setattr(plan, key, value)
            changed.append(key)
    if changed:
        record_audit(
            db,
            action="platform.plan_updated",
            organization_id=None,
            actor_user_id=actor.id,
            target_type="plan",
            target_id=plan.id,
            details={"fields": sorted(changed)},
        )
        db.flush()
    return plan


def delete_plan(db: Session, plan_id: uuid.UUID, *, actor: User) -> None:
    """Delete a plan nobody is subscribed to. Otherwise archive it instead: deleting a
    plan out from under a paying customer would destroy what they agreed to."""
    plan = get_plan(db, plan_id)
    subscribers = subscriber_count(db, plan.id)
    if subscribers:
        raise ConflictError(
            f"{subscribers} organization(s) are on this plan. Archive it instead, or move "
            "them to another plan first."
        )
    if db.scalar(select(Payment.id).where(Payment.plan_id == plan.id).limit(1)):
        raise ConflictError("Customers have paid for this plan. Archive it instead.")
    # Cancelled subscriptions still point at the plan (RESTRICT), so they go with it. Their
    # organizations stay on the free tier: without the row, an unexpired trial would restart.
    now = datetime.now(UTC)
    canceled = db.scalars(
        delete(Subscription)
        .where(Subscription.plan_id == plan.id, Subscription.status == SubscriptionStatus.CANCELED)
        .returning(Subscription.organization_id)
    ).all()
    db.execute(
        update(Organization)
        .where(Organization.id.in_(canceled), Organization.trial_ends_at > now)
        .values(trial_ends_at=now)
    )
    record_audit(
        db,
        action="platform.plan_deleted",
        organization_id=None,
        actor_user_id=actor.id,
        target_type="plan",
        target_id=plan.id,
        details={"slug": plan.slug, "name": plan.name, "canceled_subscriptions": len(canceled)},
    )
    db.delete(plan)
    db.flush()


# --------------------------------------------------------------------------- discounts


def list_discounts(db: Session) -> list[Discount]:
    return list(db.scalars(select(Discount).order_by(Discount.code)))


def get_discount(db: Session, discount_id: uuid.UUID) -> Discount:
    discount = db.get(Discount, discount_id)
    if discount is None:
        raise NotFoundError("Discount not found.")
    return discount


def create_discount(
    db: Session,
    *,
    code: str,
    type: DiscountType,
    actor: User,
    percent_off_bp: int | None = None,
    amount_off_minor: int | None = None,
    currency: str | None = None,
    plan_id: uuid.UUID | None = None,
    max_redemptions: int | None = None,
    expires_at: datetime | None = None,
    description: str | None = None,
) -> Discount:
    normalized = normalize_code(code)
    percent_off_bp, amount_off_minor, currency = _discount_terms(
        db, type, percent_off_bp, amount_off_minor, currency, plan_id
    )
    discount = Discount(
        code=normalized,
        description=description,
        type=type,
        percent_off_bp=percent_off_bp,
        amount_off_minor=amount_off_minor,
        currency=currency,
        plan_id=plan_id,
        max_redemptions=max_redemptions,
        expires_at=expires_at,
    )
    try:
        with db.begin_nested():
            db.add(discount)
            db.flush()
    except IntegrityError as exc:
        raise ConflictError(f"Discount code {normalized} already exists.") from exc
    record_audit(
        db,
        action="platform.discount_created",
        organization_id=None,
        actor_user_id=actor.id,
        target_type="discount",
        target_id=discount.id,
        details={"code": normalized},
    )
    db.flush()
    return discount


def _discount_terms(
    db: Session,
    type: DiscountType,
    percent_off_bp: int | None,
    amount_off_minor: int | None,
    currency: str | None,
    plan_id: uuid.UUID | None,
) -> tuple[int | None, int | None, str | None]:
    """(percent_off_bp, amount_off_minor, currency) as stored for a discount of this type."""
    plan = get_plan(db, plan_id) if plan_id is not None else None  # 404 for an unknown plan
    if type == DiscountType.PERCENTAGE:
        if percent_off_bp is None or not 1 <= percent_off_bp <= 10000:
            raise ValidationError("A percentage discount needs percent_off_bp between 1 and 10000.")
        return percent_off_bp, None, None  # a percentage works in any currency
    if amount_off_minor is None or amount_off_minor <= 0:
        raise ValidationError("A fixed discount needs a positive amount_off_minor.")
    if currency is None and plan is not None and len(plan.prices) == 1:
        currency = next(iter(plan.prices))  # the only currency the plan is sold in
    if currency is None:
        raise ValidationError("A fixed discount needs a currency.")
    if plan is not None and currency not in plan.prices:
        raise ValidationError(f"{plan.name} is not sold in {currency}, so the amount cannot apply.")
    return None, amount_off_minor, currency


#: Checked together: changing any of them re-runs the rules a new discount must pass.
_DISCOUNT_TERMS = ("type", "percent_off_bp", "amount_off_minor", "currency", "plan_id")


def update_discount(db: Session, discount_id: uuid.UUID, *, actor: User, **fields: Any) -> Discount:
    """Change only the fields given. Payments keep the amount they were charged, so new
    terms apply from the next checkout."""
    discount = get_discount(db, discount_id)
    # null for a column that cannot be empty means "leave it", as update_plan treats it.
    fields = {
        k: v for k, v in fields.items() if v is not None or k not in ("code", "type", "is_active")
    }
    updates: dict[str, Any] = {
        k: fields[k]
        for k in ("description", "max_redemptions", "expires_at", "is_active")
        if k in fields
    }
    if "code" in fields:
        updates["code"] = normalize_code(fields["code"])
    if any(key in fields for key in _DISCOUNT_TERMS):
        terms = {key: fields.get(key, getattr(discount, key)) for key in _DISCOUNT_TERMS}
        updates["percent_off_bp"], updates["amount_off_minor"], updates["currency"] = (
            _discount_terms(db, **terms)
        )
        updates["type"], updates["plan_id"] = terms["type"], terms["plan_id"]
    changed = sorted(k for k, v in updates.items() if getattr(discount, k) != v)
    if not changed:
        return discount
    try:
        with db.begin_nested():
            for key in changed:
                setattr(discount, key, updates[key])
            db.flush()
    except IntegrityError as exc:
        if "code" not in changed:
            raise
        raise ConflictError(f"Discount code {updates['code']} already exists.") from exc
    record_audit(
        db,
        action="platform.discount_updated",
        organization_id=None,
        actor_user_id=actor.id,
        target_type="discount",
        target_id=discount.id,
        details={"fields": changed},
    )
    db.flush()
    return discount


def delete_discount(db: Session, discount_id: uuid.UUID, *, actor: User) -> None:
    discount = get_discount(db, discount_id)
    record_audit(
        db,
        action="platform.discount_deleted",
        organization_id=None,
        actor_user_id=actor.id,
        target_type="discount",
        target_id=discount.id,
        details={"code": discount.code, "times_redeemed": discount.times_redeemed},
    )
    db.delete(discount)  # subscriptions keep working: discount_id is ON DELETE SET NULL
    db.flush()


def apply_discount(price_minor: int, discount: Discount) -> int:
    """Price after the discount, never below zero. Integer arithmetic throughout:
    percentage uses floor division, so we never charge a fraction of a paisa."""
    if discount.type == DiscountType.PERCENTAGE:
        if discount.percent_off_bp is None:  # guaranteed by value_matches_type
            raise ValidationError(f"Discount {discount.code} has no percentage set.")
        off = price_minor * discount.percent_off_bp // 10000
    else:
        if discount.amount_off_minor is None:
            raise ValidationError(f"Discount {discount.code} has no amount set.")
        off = discount.amount_off_minor
    return max(0, price_minor - off)


def redeemable(
    discount: Discount, plan: Plan, currency: str, *, now: datetime | None = None
) -> bool:
    now = now or datetime.now(UTC)
    if not discount.is_active:
        return False
    if discount.expires_at is not None and discount.expires_at <= now:
        return False
    if discount.max_redemptions is not None and discount.times_redeemed >= discount.max_redemptions:
        return False
    if discount.currency is not None and discount.currency != currency:
        return False  # a fixed amount only means something in its own currency
    return discount.plan_id is None or discount.plan_id == plan.id


def quote(
    db: Session, plan: Plan, currency: str, code: str | None, *, now: datetime | None = None
) -> tuple[int, Discount | None]:
    """(price after discount, discount applied). Raises if the code cannot be used,
    so the customer is told why instead of silently paying full price."""
    price = plan.prices.get(currency)
    if price is None:
        raise ValidationError(f"{plan.name} is not sold in {currency}.")
    if not code or price == 0:  # a free plan needs no code, so none is used up
        return price, None
    discount = db.scalar(select(Discount).where(Discount.code == normalize_code(code)))
    if discount is None:
        raise NotFoundError("That discount code does not exist.")
    if not redeemable(discount, plan, currency, now=now):
        raise ValidationError("That discount code cannot be used for this plan.")
    return apply_discount(price, discount), discount


# --------------------------------------------------------------------------- subscriptions


def get_subscription(db: Session, organization_id: uuid.UUID) -> Subscription | None:
    return db.scalar(select(Subscription).where(Subscription.organization_id == organization_id))


def trial_ends_at(db: Session, organization_id: uuid.UUID) -> datetime | None:
    """End of the trial, or None once it is over or the organization ever had a subscription."""
    if get_subscription(db, organization_id) is not None:
        return None
    end = db.scalar(select(Organization.trial_ends_at).where(Organization.id == organization_id))
    return end if end is not None and end > datetime.now(UTC) else None


def _owned_by_platform_admin(db: Session, organization_id: uuid.UUID) -> bool:
    return (
        db.scalar(
            select(OrganizationMember.id)
            .join(User, User.id == OrganizationMember.user_id)
            .where(
                OrganizationMember.organization_id == organization_id,
                OrganizationMember.role == MemberRole.OWNER,
                User.is_platform_admin,
            )
            .limit(1)
        )
        is not None
    )


def send_trial_reminders(
    db: Session, send: Callable[[OutgoingEmail], None], now: datetime | None = None
) -> int:
    """Email the owners of each active organization whose trial ends within
    TRIAL_REMINDER_DAYS, once per organization. Returns the number of emails sent."""
    now = now or datetime.now(UTC)
    orgs = db.scalars(
        select(Organization).where(
            Organization.status == OrganizationStatus.ACTIVE,
            Organization.trial_reminder_sent_at.is_(None),
            Organization.trial_ends_at > now,
            Organization.trial_ends_at <= now + timedelta(days=TRIAL_REMINDER_DAYS),
            ~select(Subscription.id)
            .where(Subscription.organization_id == Organization.id)
            .exists(),
        )
    ).all()
    sent = 0
    for org in orgs:
        if not _owned_by_platform_admin(db, org.id):  # never limited, nothing to warn about
            owners = db.scalars(
                select(User.email)
                .join(OrganizationMember, OrganizationMember.user_id == User.id)
                .where(
                    OrganizationMember.organization_id == org.id,
                    OrganizationMember.role == MemberRole.OWNER,
                    User.is_active,
                )
            ).all()
            for email in owners:
                send(trial_ending_email(email, org.name, org.trial_ends_at))
                sent += 1
        org.trial_reminder_sent_at = now
    db.flush()
    return sent


def limits_for(db: Session, organization_id: uuid.UUID) -> PlanLimits:
    """Effective limits: admin-owned → unlimited; no subscription → trial, then free tier;
    canceled or expired past the grace period → free tier; otherwise the plan's limits."""
    if _owned_by_platform_admin(db, organization_id):
        return UNLIMITED
    row = db.execute(
        select(Subscription, Plan)
        .join(Plan, Plan.id == Subscription.plan_id)
        .where(Subscription.organization_id == organization_id)
    ).first()
    if row is None:
        return TRIAL if trial_ends_at(db, organization_id) else FREE_TIER
    subscription, plan = row
    if subscription.status == SubscriptionStatus.CANCELED:
        return FREE_TIER
    end = subscription.current_period_end
    if end is not None and end + timedelta(days=EXPIRY_GRACE_DAYS) <= datetime.now(UTC):
        return FREE_TIER
    return PlanLimits(
        max_domains=plan.max_domains,
        max_members=plan.max_members,
        max_mailboxes=plan.max_mailboxes,
        max_ai_summaries_per_month=plan.max_ai_summaries_per_month,
        max_messages_per_month=plan.max_messages_per_month,
        history_retention_days=plan.history_retention_days,
        plan_name=plan.name,
    )


def assign_plan(
    db: Session,
    organization_id: uuid.UUID,
    plan_id: uuid.UUID,
    *,
    actor: User,
    status: SubscriptionStatus = SubscriptionStatus.ACTIVE,
    current_period_end: datetime | None = None,
    note: str | None = None,
) -> Subscription:
    """Put an organization on a plan (operator action; later also a paid checkout)."""
    organization = db.get(Organization, organization_id)
    if organization is None:
        raise NotFoundError("Organization not found.")
    plan = get_plan(db, plan_id)
    subscription = get_subscription(db, organization_id)
    if subscription is None:
        subscription = Subscription(organization_id=organization_id, plan_id=plan.id)
        db.add(subscription)
    subscription.plan_id = plan.id
    subscription.status = status
    subscription.current_period_end = current_period_end
    # An operator-granted period was not paid for, so it gives no credit on a switch.
    subscription.current_period_start = None
    subscription.period_value_minor = None
    subscription.period_currency = None
    subscription.note = note
    db.flush()
    record_audit(
        db,
        action="platform.subscription_assigned",
        organization_id=organization_id,
        actor_user_id=actor.id,
        target_type="subscription",
        target_id=subscription.id,
        details={"plan": plan.slug, "status": status.value},
    )
    db.flush()
    return subscription


def cancel_subscription(db: Session, organization_id: uuid.UUID, *, actor: User) -> Subscription:
    subscription = get_subscription(db, organization_id)
    if subscription is None:
        raise NotFoundError("This organization has no subscription.")
    subscription.status = SubscriptionStatus.CANCELED
    db.flush()
    record_audit(
        db,
        action="platform.subscription_canceled",
        organization_id=organization_id,
        actor_user_id=actor.id,
        target_type="subscription",
        target_id=subscription.id,
    )
    db.flush()
    return subscription


# --------------------------------------------------------------------------- enforcement


def enforce_domain_limit(db: Session, organization_id: uuid.UUID) -> None:
    """Called before adding a domain. Disabled domains still count: the row exists and
    can be re-enabled, so allowing more would let a tenant exceed their plan."""
    limits = limits_for(db, organization_id)
    if limits.max_domains is None:
        return
    current = (
        db.scalar(
            select(func.count())
            .select_from(Domain)
            .where(Domain.organization_id == organization_id)
        )
        or 0
    )
    if current >= limits.max_domains:
        raise ConflictError(
            f"Your plan allows {limits.max_domains} domain(s) and you have {current}. "
            "Upgrade your plan to add more."
        )


def enforce_mailbox_limit(db: Session, organization_id: uuid.UUID) -> None:
    """Called before connecting a mailbox. Paused mailboxes count: they can be resumed."""
    limits = limits_for(db, organization_id)
    if limits.max_mailboxes is None:
        return
    current = (
        db.scalar(
            select(func.count())
            .select_from(InboxAccount)
            .where(InboxAccount.organization_id == organization_id)
        )
        or 0
    )
    if current >= limits.max_mailboxes:
        raise ConflictError(
            f"Your plan allows {limits.max_mailboxes} mailbox(es) and you have {current}. "
            "Upgrade your plan to connect more."
        )


def enforce_member_limit(db: Session, organization_id: uuid.UUID) -> None:
    """Called before inviting or adding a member. Counts current members only;
    an unaccepted invitation does not reserve a seat."""
    limits = limits_for(db, organization_id)
    if limits.max_members is None:
        return
    current = (
        db.scalar(
            select(func.count())
            .select_from(OrganizationMember)
            .where(OrganizationMember.organization_id == organization_id)
        )
        or 0
    )
    if current >= limits.max_members:
        raise ConflictError(
            f"Your plan allows {limits.max_members} member(s) and you have {current}. "
            "Upgrade your plan to add more."
        )
