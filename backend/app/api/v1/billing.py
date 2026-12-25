"""Billing endpoints.

Two groups with different access:
- `/platform/billing/...` manages the catalogue and needs PlatformAdmin, like the rest
  of /platform. Nothing here is scoped to one organization.
- `/billing/subscription` and `/billing/plans` are what a tenant sees: their own
  subscription and usage, and the plans on offer. The owner can change plan through
  `/billing/quote`, `/billing/checkout` and `/billing/checkout/confirm` (Razorpay).
- `/billing/razorpay/webhook` has no session: Razorpay calls it, and it is trusted
  only through the HMAC signature on the raw body.
"""

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response, status
from sqlalchemy import func, select
from starlette.concurrency import run_in_threadpool

from app.api.deps import DbSession, PlatformAdmin, VerifiedAuth, require
from app.core.rate_limit import RateLimiter, get_rate_limiter
from app.database.models import (
    Domain,
    InboxAccount,
    Organization,
    OrganizationMember,
    Plan,
    Subscription,
)
from app.schemas.billing import (
    AssignPlanRequest,
    CheckoutOut,
    CheckoutRequest,
    ConfirmPaymentRequest,
    CreateDiscountRequest,
    CreatePlanRequest,
    Currency,
    DiscountOut,
    PlanOut,
    PlanUsage,
    QuoteOut,
    RazorpayOrderOut,
    SubscriptionOut,
    UpdateDiscountRequest,
    UpdatePlanRequest,
)
from app.services import ai_service, org_service, payment_service, razorpay
from app.services import billing_service as billing
from app.services.errors import NotFoundError
from app.services.org_service import OrgContext
from app.services.permissions import Permission

router = APIRouter(tags=["billing"])

BillingManager = Annotated[OrgContext, Depends(require(Permission.BILLING_MANAGE))]
Limiter = Annotated[RateLimiter, Depends(get_rate_limiter)]


def _plan_out(plan: Plan, subscribers: int = 0) -> PlanOut:
    return PlanOut(
        id=plan.id,
        slug=plan.slug,
        name=plan.name,
        description=plan.description,
        prices=plan.prices,
        interval=plan.interval,
        status=plan.status,
        max_domains=plan.max_domains,
        max_members=plan.max_members,
        max_mailboxes=plan.max_mailboxes,
        max_ai_summaries_per_month=plan.max_ai_summaries_per_month,
        max_messages_per_month=plan.max_messages_per_month,
        history_retention_days=plan.history_retention_days,
        sort_order=plan.sort_order,
        subscriber_count=subscribers,
    )


# --------------------------------------------------------------------------- tenant


@router.get("/billing/plans", response_model=list[PlanOut])
def list_available_plans(auth: VerifiedAuth, db: DbSession) -> list[PlanOut]:
    """Plans on offer. Any verified user may look at the catalogue."""
    return [_plan_out(plan, n) for plan, n in billing.list_plans(db)]


@router.get("/billing/subscription", response_model=SubscriptionOut)
def current_subscription(auth: VerifiedAuth, db: DbSession) -> SubscriptionOut:
    """The caller's organization: its plan (if any) and its usage against the limits."""
    ctx = org_service.resolve_context(db, auth.session, auth.user)
    return _subscription_out(db, ctx.organization.id)


def _quote_out(q: payment_service.Quote) -> QuoteOut:
    return QuoteOut(
        plan_id=q.plan.id,
        plan_name=q.plan.name,
        currency=q.currency,
        price_minor=q.price_minor,
        credit_minor=q.credit_minor,
        due_minor=q.due_minor,
        discount_code=q.discount.code if q.discount else None,
    )


@router.get("/billing/quote", response_model=QuoteOut)
def get_quote(
    plan_id: uuid.UUID,
    currency: Currency,
    ctx: BillingManager,
    db: DbSession,
    discount_code: str | None = None,
) -> QuoteOut:
    """What switching to `plan_id` would cost now in `currency`, committing to nothing."""
    return _quote_out(
        payment_service.quote(db, ctx.organization.id, plan_id, currency, discount_code)
    )


@router.post("/billing/checkout", response_model=CheckoutOut)
def checkout(
    body: CheckoutRequest, ctx: BillingManager, db: DbSession, limiter: Limiter
) -> CheckoutOut:
    """Switch now when nothing is due, otherwise open a Razorpay order to pay."""
    limiter.hit("billing-checkout", str(ctx.user.id), limit=20, window_seconds=3600)
    q, payment = payment_service.checkout(
        db,
        ctx.organization.id,
        body.plan_id,
        body.currency,
        body.discount_code,
        actor_user_id=ctx.user.id,
    )
    db.commit()
    if payment is None:
        return CheckoutOut(status="switched", quote=_quote_out(q), order=None)
    return CheckoutOut(
        status="payment_required",
        quote=_quote_out(q),
        order=RazorpayOrderOut(
            key_id=razorpay.key_id(),
            order_id=payment.razorpay_order_id,
            amount_minor=payment.amount_minor,
            currency=payment.currency,
        ),
    )


@router.post("/billing/checkout/confirm", response_model=SubscriptionOut)
def confirm_payment(
    body: ConfirmPaymentRequest, ctx: BillingManager, db: DbSession
) -> SubscriptionOut:
    """Called by the browser with what Razorpay Checkout returned on success."""
    payment_service.confirm(
        db,
        ctx.organization.id,
        order_id=body.razorpay_order_id,
        payment_id=body.razorpay_payment_id,
        signature=body.razorpay_signature,
        actor_user_id=ctx.user.id,
    )
    db.commit()
    return _subscription_out(db, ctx.organization.id)


@router.post("/billing/razorpay/webhook")
async def razorpay_webhook(
    request: Request,
    db: DbSession,
    x_razorpay_signature: Annotated[str | None, Header()] = None,
) -> dict[str, str]:
    """No session or CSRF: Razorpay calls this. The signature is the only trust."""
    raw_body = await request.body()  # signed bytes: must not be re-serialized

    def process() -> None:
        payment_service.handle_webhook(db, raw_body, x_razorpay_signature)
        db.commit()

    await run_in_threadpool(process)  # the session is synchronous; keep the loop free
    return {"status": "ok"}


# --------------------------------------------------------------------------- platform: plans


@router.get("/platform/billing/plans", response_model=list[PlanOut])
def list_all_plans(admin: PlatformAdmin, db: DbSession) -> list[PlanOut]:
    return [_plan_out(plan, n) for plan, n in billing.list_plans(db, include_hidden=True)]


@router.post("/platform/billing/plans", status_code=status.HTTP_201_CREATED, response_model=PlanOut)
def create_plan(body: CreatePlanRequest, admin: PlatformAdmin, db: DbSession) -> PlanOut:
    plan = billing.create_plan(db, actor=admin, **body.model_dump())
    db.commit()
    return _plan_out(plan)


@router.patch("/platform/billing/plans/{plan_id}", response_model=PlanOut)
def update_plan(
    plan_id: uuid.UUID, body: UpdatePlanRequest, admin: PlatformAdmin, db: DbSession
) -> PlanOut:
    # exclude_unset: a limit sent as null means "unlimited"; an omitted one is unchanged.
    plan = billing.update_plan(db, plan_id, actor=admin, **body.model_dump(exclude_unset=True))
    db.commit()
    subscribers = db.scalar(
        select(func.count()).select_from(Subscription).where(Subscription.plan_id == plan.id)
    )
    return _plan_out(plan, int(subscribers or 0))


@router.delete("/platform/billing/plans/{plan_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_plan(plan_id: uuid.UUID, admin: PlatformAdmin, db: DbSession) -> Response:
    billing.delete_plan(db, plan_id, actor=admin)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------------------------------- platform: discounts


@router.get("/platform/billing/discounts", response_model=list[DiscountOut])
def list_discounts(admin: PlatformAdmin, db: DbSession) -> list[DiscountOut]:
    return [DiscountOut.model_validate(d, from_attributes=True) for d in billing.list_discounts(db)]


@router.post(
    "/platform/billing/discounts", status_code=status.HTTP_201_CREATED, response_model=DiscountOut
)
def create_discount(
    body: CreateDiscountRequest, admin: PlatformAdmin, db: DbSession
) -> DiscountOut:
    discount = billing.create_discount(db, actor=admin, **body.model_dump())
    db.commit()
    return DiscountOut.model_validate(discount, from_attributes=True)


@router.patch("/platform/billing/discounts/{discount_id}", response_model=DiscountOut)
def update_discount(
    discount_id: uuid.UUID, body: UpdateDiscountRequest, admin: PlatformAdmin, db: DbSession
) -> DiscountOut:
    discount = billing.update_discount(
        db, discount_id, actor=admin, **body.model_dump(exclude_unset=True)
    )
    db.commit()
    return DiscountOut.model_validate(discount, from_attributes=True)


@router.delete("/platform/billing/discounts/{discount_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_discount(discount_id: uuid.UUID, admin: PlatformAdmin, db: DbSession) -> Response:
    billing.delete_discount(db, discount_id, actor=admin)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------------------------------- platform: assignment


@router.get(
    "/platform/organizations/{organization_id}/subscription", response_model=SubscriptionOut
)
def get_organization_subscription(
    organization_id: uuid.UUID, admin: PlatformAdmin, db: DbSession
) -> SubscriptionOut:
    if db.get(Organization, organization_id) is None:
        raise NotFoundError("Organization not found.")
    return _subscription_out(db, organization_id)


@router.put(
    "/platform/organizations/{organization_id}/subscription", response_model=SubscriptionOut
)
def assign_subscription(
    organization_id: uuid.UUID, body: AssignPlanRequest, admin: PlatformAdmin, db: DbSession
) -> SubscriptionOut:
    billing.assign_plan(
        db,
        organization_id,
        body.plan_id,
        actor=admin,
        status=body.status,
        current_period_end=body.current_period_end,
        note=body.note,
    )
    db.commit()
    return _subscription_out(db, organization_id)


@router.delete(
    "/platform/organizations/{organization_id}/subscription", response_model=SubscriptionOut
)
def cancel_subscription(
    organization_id: uuid.UUID, admin: PlatformAdmin, db: DbSession
) -> SubscriptionOut:
    billing.cancel_subscription(db, organization_id, actor=admin)
    db.commit()
    return _subscription_out(db, organization_id)


def _subscription_out(db: DbSession, organization_id: uuid.UUID) -> SubscriptionOut:
    subscription = billing.get_subscription(db, organization_id)
    limits = billing.limits_for(db, organization_id)
    plan = db.get(Plan, subscription.plan_id) if subscription else None
    domains = db.scalar(
        select(func.count()).select_from(Domain).where(Domain.organization_id == organization_id)
    )
    members = db.scalar(
        select(func.count())
        .select_from(OrganizationMember)
        .where(OrganizationMember.organization_id == organization_id)
    )
    mailboxes = db.scalar(
        select(func.count())
        .select_from(InboxAccount)
        .where(InboxAccount.organization_id == organization_id)
    )
    return SubscriptionOut(
        plan=_plan_out(plan) if plan else None,
        status=subscription.status if subscription else None,
        current_period_end=subscription.current_period_end if subscription else None,
        trial_ends_at=billing.trial_ends_at(db, organization_id),
        currency=subscription.period_currency if subscription else None,
        usage=PlanUsage(
            domains_used=int(domains or 0),
            domains_limit=limits.max_domains,
            members_used=int(members or 0),
            members_limit=limits.max_members,
            mailboxes_used=int(mailboxes or 0),
            mailboxes_limit=limits.max_mailboxes,
            ai_used=ai_service.used_this_month(db, organization_id, datetime.now(UTC)),
            ai_limit=limits.max_ai_summaries_per_month,
            max_messages_per_month=limits.max_messages_per_month,
            history_retention_days=limits.history_retention_days,
        ),
    )
