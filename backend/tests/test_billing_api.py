"""Plans, discounts, subscriptions and plan-limit enforcement.

Money is integer paise throughout; every assertion here is on exact integers.
"""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database.models import AiUsage, Organization, User
from app.services.billing_service import (
    EXPIRY_GRACE_DAYS,
    FREE_TIER,
    TRIAL_MAX_AI_SUMMARIES,
    TRIAL_REMINDER_DAYS,
    apply_discount,
    send_trial_reminders,
)
from app.services.email import OutgoingEmail
from tests.conftest import ApiHarness

pytestmark = pytest.mark.integration

API = "/api/v1"


def _promote(api: ApiHarness, email: str) -> None:
    with api.sessions() as db:
        db.scalars(select(User).where(User.email == email)).one().is_platform_admin = True
        db.commit()


@pytest.fixture
def admin(api: ApiHarness) -> TestClient:
    client = api.signup("root@platform.example", "Root")
    _promote(api, "root@platform.example")
    return client


@pytest.fixture
def owner(api: ApiHarness) -> TestClient:
    return api.signup("owner@acme.example", "Acme")


def _plan(admin: TestClient, **over: object) -> dict:  # type: ignore[type-arg]
    body = {
        "name": "Pro",
        "prices": {"INR": 99900},  # ₹999.00
        "interval": "monthly",
        "status": "active",
        "max_domains": 10,
    } | over
    resp = admin.post(f"{API}/platform/billing/plans", json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()  # type: ignore[no-any-return]


# --------------------------------------------------------------------------- access control


def test_only_platform_admins_manage_the_catalogue(owner: TestClient) -> None:
    for method, path in [
        ("GET", "/platform/billing/plans"),
        ("POST", "/platform/billing/plans"),
        ("GET", "/platform/billing/discounts"),
        ("POST", "/platform/billing/discounts"),
    ]:
        assert owner.request(method, f"{API}{path}", json={}).status_code == 403
    # ...but any verified user may see what is on offer and their own subscription.
    assert owner.get(f"{API}/billing/plans").status_code == 200
    assert owner.get(f"{API}/billing/subscription").status_code == 200


def test_anonymous_cannot_see_billing(api: ApiHarness) -> None:
    anon = api.client()
    assert anon.get(f"{API}/billing/plans").status_code == 401
    assert anon.get(f"{API}/platform/billing/plans").status_code == 401


# --------------------------------------------------------------------------- plans


def test_create_update_and_list_plans(admin: TestClient, owner: TestClient) -> None:
    created = _plan(admin, name="Pro Monthly")
    assert created["slug"] == "pro-monthly" and created["prices"] == {"INR": 99900}
    assert created["subscriber_count"] == 0

    draft = _plan(admin, name="Secret", status="draft")
    # Customers see active plans only; the operator sees everything.
    assert [p["name"] for p in owner.get(f"{API}/billing/plans").json()] == ["Pro Monthly"]
    assert {p["name"] for p in admin.get(f"{API}/platform/billing/plans").json()} == {
        "Pro Monthly",
        "Secret",
    }

    patched = admin.patch(
        f"{API}/platform/billing/plans/{created['id']}",
        json={"prices": {"INR": 149900}, "max_domains": 25},
    )
    assert patched.status_code == 200
    assert (patched.json()["prices"], patched.json()["max_domains"]) == ({"INR": 149900}, 25)
    # An omitted field is untouched.
    assert patched.json()["name"] == "Pro Monthly"
    assert admin.delete(f"{API}/platform/billing/plans/{draft['id']}").status_code == 204


def test_a_limit_can_be_set_to_unlimited(admin: TestClient) -> None:
    plan = _plan(admin, max_domains=3)
    patched = admin.patch(f"{API}/platform/billing/plans/{plan['id']}", json={"max_domains": None})
    assert patched.status_code == 200 and patched.json()["max_domains"] is None


@pytest.mark.parametrize("limit", ["max_mailboxes", "max_ai_summaries_per_month"])
def test_a_plan_limits_master_inbox_features(admin: TestClient, limit: str) -> None:
    plan = _plan(admin, **{limit: 3})
    assert plan[limit] == 3
    url = f"{API}/platform/billing/plans/{plan['id']}"
    assert admin.patch(url, json={limit: 0}).status_code == 422
    patched = admin.patch(url, json={limit: None})
    assert patched.status_code == 200 and patched.json()[limit] is None


def test_plan_in_use_cannot_be_deleted(
    admin: TestClient, owner: TestClient, api: ApiHarness
) -> None:
    plan = _plan(admin)
    org_id = admin.get(f"{API}/platform/organizations", params={"search": "acme"}).json()["items"][
        0
    ]["id"]
    assert (
        admin.put(
            f"{API}/platform/organizations/{org_id}/subscription", json={"plan_id": plan["id"]}
        ).status_code
        == 200
    )
    blocked = admin.delete(f"{API}/platform/billing/plans/{plan['id']}")
    assert blocked.status_code == 409 and "Archive it instead" in blocked.json()["detail"]
    # Archiving is the way out, and the subscriber keeps working.
    assert (
        admin.patch(
            f"{API}/platform/billing/plans/{plan['id']}", json={"status": "archived"}
        ).status_code
        == 200
    )
    assert owner.get(f"{API}/billing/subscription").json()["plan"]["name"] == "Pro"

    # Cancelled, the organization is no longer on the plan: it isn't counted, the interval
    # can change, and the plan can go. The organization stays on the free tier rather than
    # getting the rest of its trial back.
    assert admin.delete(f"{API}/platform/organizations/{org_id}/subscription").status_code == 200
    listed = admin.get(f"{API}/platform/billing/plans").json()
    assert next(p for p in listed if p["id"] == plan["id"])["subscriber_count"] == 0
    url = f"{API}/platform/billing/plans/{plan['id']}"
    assert admin.patch(url, json={"interval": "yearly"}).status_code == 200
    assert admin.delete(url).status_code == 204
    after = owner.get(f"{API}/billing/subscription").json()
    assert after["plan"] is None and after["trial_ends_at"] is None
    assert after["usage"]["domains_limit"] == FREE_TIER.max_domains


def test_interval_is_fixed_once_customers_are_on_a_plan(
    admin: TestClient, owner: TestClient
) -> None:
    """A pending payment buys a period of the plan's interval: a month's payment must not
    turn into a year."""
    plan = _plan(admin)
    url = f"{API}/platform/billing/plans/{plan['id']}"
    org_id = admin.get(f"{API}/platform/organizations", params={"search": "acme"}).json()["items"][
        0
    ]["id"]
    admin.put(f"{API}/platform/organizations/{org_id}/subscription", json={"plan_id": plan["id"]})

    blocked = admin.patch(url, json={"interval": "yearly"})
    assert blocked.status_code == 409 and "Create a new plan" in blocked.json()["detail"]
    # Everything else stays editable, prices included, and resending the interval is fine.
    edited = admin.patch(
        url,
        json={"name": "Pro Plus", "prices": {"INR": 149900, "USD": 1800}, "interval": "monthly"},
    )
    assert edited.status_code == 200, edited.text
    assert (edited.json()["name"], edited.json()["prices"]) == (
        "Pro Plus",
        {"INR": 149900, "USD": 1800},
    )


def test_invalid_plans_are_rejected(admin: TestClient) -> None:
    for body in (
        {"name": "X", "prices": {"INR": 100}, "interval": "monthly"},  # name too short
        {"name": "Bad interval", "prices": {"INR": 0}, "interval": "fortnightly"},
        {"name": "Zero limit", "prices": {"INR": 0}, "interval": "monthly", "max_domains": 0},
    ):
        assert admin.post(f"{API}/platform/billing/plans", json=body).status_code == 422


# --------------------------------------------------------------------------- discounts


def test_discount_maths_is_exact_integer_arithmetic(api: ApiHarness) -> None:
    """apply_discount never produces a fraction of a paisa and never goes negative."""

    class FakeDiscount:
        def __init__(self, type_: str, bp: int | None = None, amount: int | None = None) -> None:
            from app.database.models.enums import DiscountType

            self.type = DiscountType(type_)
            self.percent_off_bp = bp
            self.amount_off_minor = amount
            self.code = "X"

    assert apply_discount(99900, FakeDiscount("percentage", bp=1000)) == 89910  # 10% off
    assert apply_discount(99900, FakeDiscount("percentage", bp=10000)) == 0  # 100% off
    assert apply_discount(333, FakeDiscount("percentage", bp=3333)) == 223  # floor, not 222.99
    assert apply_discount(50000, FakeDiscount("fixed", amount=20000)) == 30000
    assert apply_discount(10000, FakeDiscount("fixed", amount=99999)) == 0  # never negative


def test_create_and_redeem_rules(admin: TestClient, api: ApiHarness) -> None:
    _plan(admin)
    resp = admin.post(
        f"{API}/platform/billing/discounts",
        json={"code": "launch50", "type": "percentage", "percent_off_bp": 5000},
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["code"] == "LAUNCH50"  # normalized to uppercase
    assert (
        admin.post(
            f"{API}/platform/billing/discounts",
            json={"code": "LAUNCH50", "type": "percentage", "percent_off_bp": 1000},
        ).status_code
        == 409
    )

    # Type and value must agree.
    assert (
        admin.post(
            f"{API}/platform/billing/discounts",
            json={"code": "BADPCT", "type": "percentage", "amount_off_minor": 100},
        ).status_code
        == 400
    )
    assert (
        admin.post(
            f"{API}/platform/billing/discounts",
            json={"code": "OVER", "type": "percentage", "percent_off_bp": 10001},
        ).status_code
        == 422
    )

    listed = admin.get(f"{API}/platform/billing/discounts").json()
    assert [d["code"] for d in listed] == ["LAUNCH50"]
    did = listed[0]["id"]
    assert (
        admin.patch(f"{API}/platform/billing/discounts/{did}", json={"is_active": False}).json()[
            "is_active"
        ]
        is False
    )
    assert admin.delete(f"{API}/platform/billing/discounts/{did}").status_code == 204
    assert admin.get(f"{API}/platform/billing/discounts").json() == []


def test_deleting_a_discount_leaves_the_subscription_working(
    admin: TestClient, owner: TestClient, api: ApiHarness
) -> None:
    plan = _plan(admin)
    code = admin.post(
        f"{API}/platform/billing/discounts",
        json={"code": "KEEP10", "type": "fixed", "amount_off_minor": 10000, "currency": "INR"},
    ).json()
    org_id = admin.get(f"{API}/platform/organizations", params={"search": "acme"}).json()["items"][
        0
    ]["id"]
    admin.put(f"{API}/platform/organizations/{org_id}/subscription", json={"plan_id": plan["id"]})
    with api.sessions() as db:
        from app.database.models import Subscription

        sub = db.scalars(select(Subscription)).one()
        sub.discount_id = __import__("uuid").UUID(code["id"])
        db.commit()
    assert admin.delete(f"{API}/platform/billing/discounts/{code['id']}").status_code == 204
    # ON DELETE SET NULL: the customer keeps their plan.
    assert owner.get(f"{API}/billing/subscription").json()["plan"]["name"] == "Pro"


def test_a_plan_has_a_price_in_inr_usd_or_both(admin: TestClient) -> None:
    both = _plan(admin, name="Pro", prices={"INR": 99900, "USD": 1200})  # ₹999 or $12
    assert both["prices"] == {"INR": 99900, "USD": 1200}
    assert _plan(admin, name="Pro USD", prices={"USD": 1200})["prices"] == {"USD": 1200}
    url = f"{API}/platform/billing/plans"
    new = lambda prices: admin.post(  # noqa: E731
        url, json={"name": "Priced", "prices": prices, "interval": "monthly"}
    )
    for bad in ({"EUR": 100}, {"usd": 100}, {"INR": -1}):
        assert new(bad).status_code == 422, bad
    for bad in ({}, {"INR": 50}):  # no price at all; below Razorpay's ₹1 minimum
        assert new(bad).status_code == 400, bad
    # Sent prices replace them all: leaving USD out stops selling the plan in dollars.
    patched = admin.patch(f"{url}/{both['id']}", json={"prices": {"INR": 89900}})
    assert patched.json()["prices"] == {"INR": 89900}


def test_a_fixed_discount_only_applies_in_its_own_currency(
    admin: TestClient, api: ApiHarness
) -> None:
    """10000 paise off must never become 10000 cents ($100) off a payment in dollars."""
    inr = _plan(admin, name="Pro INR")
    usd = _plan(admin, name="Pro USD", prices={"USD": 1200})
    both = _plan(admin, name="Pro Both", prices={"INR": 99900, "USD": 1200})
    post = lambda body: admin.post(f"{API}/platform/billing/discounts", json=body)  # noqa: E731

    # The currency comes from a plan sold in only one, and the plan must be sold in it.
    tied = post({"code": "USD5", "type": "fixed", "amount_off_minor": 500, "plan_id": usd["id"]})
    assert tied.status_code == 201, tied.text
    assert tied.json()["currency"] == "USD"
    clash = {"type": "fixed", "amount_off_minor": 500, "currency": "INR", "plan_id": usd["id"]}
    assert post({"code": "CLASH", **clash}).status_code == 400
    # A code for any plan, or one sold in both currencies, must say which it is in.
    assert post({"code": "NOCUR", "type": "fixed", "amount_off_minor": 500}).status_code == 400
    ambiguous = {"type": "fixed", "amount_off_minor": 500, "plan_id": both["id"]}
    assert post({"code": "AMBIGUOUS", **ambiguous}).status_code == 400
    any_inr = post({"code": "RS100", "type": "fixed", "amount_off_minor": 10000, "currency": "INR"})
    assert any_inr.status_code == 201
    # A percentage works in any currency and stores none.
    pct = post({"code": "HALF", "type": "percentage", "percent_off_bp": 5000, "currency": "USD"})
    assert pct.json()["currency"] is None

    from app.database.models import Plan
    from app.services.billing_service import quote

    with api.sessions() as db:
        inr_plan = db.get(Plan, __import__("uuid").UUID(inr["id"]))
        usd_plan = db.get(Plan, __import__("uuid").UUID(usd["id"]))
        both_plan = db.get(Plan, __import__("uuid").UUID(both["id"]))
        assert inr_plan is not None and usd_plan is not None and both_plan is not None
        assert quote(db, inr_plan, "INR", "RS100")[0] == 99900 - 10000
        with pytest.raises(Exception, match="cannot be used"):
            quote(db, usd_plan, "USD", "RS100")  # rupee code on a dollar payment
        assert quote(db, usd_plan, "USD", "HALF")[0] == 600
        # One plan, two currencies: the rupee code works only when paying in rupees.
        assert quote(db, both_plan, "INR", "RS100")[0] == 99900 - 10000
        with pytest.raises(Exception, match="cannot be used"):
            quote(db, both_plan, "USD", "RS100")
        with pytest.raises(Exception, match="not sold in INR"):
            quote(db, usd_plan, "INR", None)


def test_editing_a_discount_checks_it_like_a_new_one(admin: TestClient) -> None:
    inr = _plan(admin, name="Pro INR")
    usd = _plan(admin, name="Pro USD", prices={"USD": 1200})
    post = lambda body: admin.post(f"{API}/platform/billing/discounts", json=body)  # noqa: E731
    half = post({"code": "HALF", "type": "percentage", "percent_off_bp": 5000}).json()
    post({"code": "TAKEN", "type": "percentage", "percent_off_bp": 1000})
    url = f"{API}/platform/billing/discounts/{half['id']}"

    assert admin.patch(url, json={"code": "taken"}).status_code == 409  # uppercased, then unique
    assert admin.patch(url, json={"type": "fixed"}).status_code == 400  # but no amount given
    moved = admin.patch(
        url,
        json={"code": "five-off", "type": "fixed", "amount_off_minor": 500, "plan_id": usd["id"]},
    )
    assert moved.status_code == 200, moved.text
    body = moved.json()
    # The currency comes from the plan, and the old percentage is gone.
    assert (body["code"], body["percent_off_bp"], body["amount_off_minor"], body["currency"]) == (
        "FIVE-OFF",
        None,
        500,
        "USD",
    )
    # 500 cents off cannot become 500 paise off a rupee plan.
    assert admin.patch(url, json={"plan_id": inr["id"]}).status_code == 400
    # null for a field that cannot be empty leaves it as it was.
    kept = admin.patch(url, json={"code": None, "type": None, "is_active": None})
    assert kept.status_code == 200 and (kept.json()["code"], kept.json()["is_active"]) == (
        "FIVE-OFF",
        True,
    )


# --------------------------------------------------------------------------- subscriptions


def _end_trial(api: ApiHarness, name: str) -> None:
    with api.sessions() as db:
        org = db.scalars(select(Organization).where(Organization.name == name)).one()
        org.trial_ends_at = datetime.now(UTC) - timedelta(minutes=1)
        db.commit()


def test_new_organization_gets_an_unlimited_trial(owner: TestClient) -> None:
    body = owner.get(f"{API}/billing/subscription").json()
    assert body["plan"] is None and body["status"] is None
    assert body["trial_ends_at"] is not None
    assert body["usage"]["domains_limit"] is None and body["usage"]["members_limit"] is None
    assert body["usage"]["ai_used"] == 0
    assert body["usage"]["ai_limit"] == TRIAL_MAX_AI_SUMMARIES  # AI is limited even then
    # ...and that is really unenforced, not merely displayed as null.
    for i in range(3):
        assert owner.post(f"{API}/domains", json={"domain": f"trial{i}.example"}).status_code == 201


def test_after_the_trial_the_free_tier_applies(owner: TestClient, api: ApiHarness) -> None:
    assert owner.post(f"{API}/domains", json={"domain": "one.example"}).status_code == 201
    _end_trial(api, "Acme")
    body = owner.get(f"{API}/billing/subscription").json()
    assert body["trial_ends_at"] is None
    assert body["usage"]["domains_limit"] == FREE_TIER.max_domains == 1
    assert body["usage"]["members_limit"] == FREE_TIER.max_members == 1
    assert body["usage"]["ai_limit"] == FREE_TIER.max_ai_summaries_per_month == 100
    blocked = owner.post(f"{API}/domains", json={"domain": "two.example"})
    assert blocked.status_code == 409 and "allows 1 domain" in blocked.json()["detail"]


def test_usage_counts_this_months_ai_uses(
    admin: TestClient, owner: TestClient, api: ApiHarness
) -> None:
    this_month = datetime.now(UTC).date().replace(day=1)
    last_month = (this_month - timedelta(days=1)).replace(day=1)
    with api.sessions() as db:
        org_id = db.scalars(select(Organization.id).where(Organization.name == "Acme")).one()
        db.add(AiUsage(organization_id=org_id, month=this_month, summaries=3))
        db.add(AiUsage(organization_id=org_id, month=last_month, summaries=7))
        db.commit()

    assert owner.get(f"{API}/billing/subscription").json()["usage"]["ai_used"] == 3
    platform = admin.get(f"{API}/platform/organizations/{org_id}/subscription").json()
    assert platform["usage"]["ai_used"] == 3  # the platform admin sees it too


def test_platform_admin_organization_is_never_limited(admin: TestClient, api: ApiHarness) -> None:
    _end_trial(api, "Root")
    assert admin.get(f"{API}/billing/subscription").json()["usage"]["domains_limit"] is None
    for i in range(3):
        assert admin.post(f"{API}/domains", json={"domain": f"root{i}.example"}).status_code == 201


def test_trial_reminder_is_sent_once_to_owners_near_the_end(
    owner: TestClient, admin: TestClient, api: ApiHarness
) -> None:
    sent: list[OutgoingEmail] = []
    soon = datetime.now(UTC) + timedelta(days=TRIAL_REMINDER_DAYS - 1)
    with api.sessions() as db:
        # Too early: 14 days left.
        assert send_trial_reminders(db, sent.append) == 0
        for org in db.scalars(select(Organization)).all():  # Acme and the admin's Root
            org.trial_ends_at = soon
        db.commit()
        assert send_trial_reminders(db, sent.append) == 1  # Root is admin-owned: skipped
        assert send_trial_reminders(db, sent.append) == 0  # once only
        db.commit()
    [email] = sent
    assert email.to == "owner@acme.example"
    assert "trial ends" in email.subject and "Acme" in email.body
    assert "/settings/billing" in email.body


def test_expired_paid_period_falls_back_after_grace(
    admin: TestClient, owner: TestClient, api: ApiHarness
) -> None:
    big = _plan(admin, name="Big", max_domains=None)
    org_id = admin.get(f"{API}/platform/organizations", params={"search": "acme"}).json()["items"][
        0
    ]["id"]
    path = f"{API}/platform/organizations/{org_id}/subscription"
    within_grace = datetime.now(UTC) - timedelta(days=EXPIRY_GRACE_DAYS - 1)
    admin.put(path, json={"plan_id": big["id"], "current_period_end": within_grace.isoformat()})
    assert owner.get(f"{API}/billing/subscription").json()["usage"]["domains_limit"] is None

    past_grace = datetime.now(UTC) - timedelta(days=EXPIRY_GRACE_DAYS + 1)
    admin.put(path, json={"plan_id": big["id"], "current_period_end": past_grace.isoformat()})
    body = owner.get(f"{API}/billing/subscription").json()
    assert body["usage"]["domains_limit"] == FREE_TIER.max_domains
    assert body["trial_ends_at"] is None  # having had a subscription ends the trial


def test_assign_change_and_cancel(admin: TestClient, owner: TestClient) -> None:
    small = _plan(admin, name="Small", max_domains=1)
    big = _plan(admin, name="Big", max_domains=None, prices={"INR": 500000})
    org_id = admin.get(f"{API}/platform/organizations", params={"search": "acme"}).json()["items"][
        0
    ]["id"]
    path = f"{API}/platform/organizations/{org_id}/subscription"

    assigned = admin.put(path, json={"plan_id": small["id"], "note": "trial"})
    assert assigned.status_code == 200 and assigned.json()["plan"]["name"] == "Small"
    # Re-assigning replaces the plan rather than creating a second subscription.
    assert admin.put(path, json={"plan_id": big["id"]}).json()["plan"]["name"] == "Big"
    assert owner.get(f"{API}/billing/subscription").json()["usage"]["domains_limit"] is None

    assert admin.delete(path).status_code == 200
    # Canceled falls back to the free tier, it does not grant unlimited.
    after = owner.get(f"{API}/billing/subscription").json()
    assert after["status"] == "canceled"
    assert after["usage"]["domains_limit"] == FREE_TIER.max_domains


def test_assign_rejects_unknown_ids(admin: TestClient) -> None:
    plan = _plan(admin)
    ghost = "00000000-0000-0000-0000-000000000000"
    assert (
        admin.put(
            f"{API}/platform/organizations/{ghost}/subscription", json={"plan_id": plan["id"]}
        ).status_code
        == 404
    )
    org_id = admin.get(f"{API}/platform/organizations").json()["items"][0]["id"]
    assert (
        admin.put(
            f"{API}/platform/organizations/{org_id}/subscription", json={"plan_id": ghost}
        ).status_code
        == 404
    )


# --------------------------------------------------------------------------- enforcement


def test_domain_limit_is_enforced_and_counts_disabled_domains(
    admin: TestClient, owner: TestClient
) -> None:
    plan = _plan(admin, name="OneDomain", max_domains=1)
    org_id = admin.get(f"{API}/platform/organizations", params={"search": "acme"}).json()["items"][
        0
    ]["id"]
    admin.put(f"{API}/platform/organizations/{org_id}/subscription", json={"plan_id": plan["id"]})

    first = owner.post(f"{API}/domains", json={"domain": "acme.example"})
    assert first.status_code == 201
    blocked = owner.post(f"{API}/domains", json={"domain": "second.example"})
    assert blocked.status_code == 409 and "allows 1 domain" in blocked.json()["detail"]

    # Disabling does not free a slot: the row (and its history) still exists.
    owner.delete(f"{API}/domains/{first.json()['domain']['id']}")
    assert owner.post(f"{API}/domains", json={"domain": "second.example"}).status_code == 409

    # Upgrading does.
    big = _plan(admin, name="Bigger", max_domains=5)
    admin.put(f"{API}/platform/organizations/{org_id}/subscription", json={"plan_id": big["id"]})
    assert owner.post(f"{API}/domains", json={"domain": "second.example"}).status_code == 201


def test_member_limit_is_enforced_on_invite_and_platform_add(
    admin: TestClient, owner: TestClient, api: ApiHarness
) -> None:
    plan = _plan(admin, name="Solo", max_members=1)
    org_id = admin.get(f"{API}/platform/organizations", params={"search": "acme"}).json()["items"][
        0
    ]["id"]
    admin.put(f"{API}/platform/organizations/{org_id}/subscription", json={"plan_id": plan["id"]})

    blocked = owner.post(
        f"{API}/organizations/current/invitations",
        json={"email": "second@acme.example", "role": "viewer"},
    )
    assert blocked.status_code == 409 and "allows 1 member" in blocked.json()["detail"]

    # The platform admin's direct add respects it too (no back door around the plan).
    admin.post(f"{API}/platform/users", json={"email": "third@acme.example"})
    assert (
        admin.post(
            f"{API}/platform/organizations/{org_id}/members",
            json={"email": "third@acme.example", "role": "viewer"},
        ).status_code
        == 409
    )


def test_history_retention_clamps_the_analytics_period(
    admin: TestClient, owner: TestClient
) -> None:
    plan = _plan(admin, name="Short", history_retention_days=7)
    org_id = admin.get(f"{API}/platform/organizations", params={"search": "acme"}).json()["items"][
        0
    ]["id"]
    admin.put(f"{API}/platform/organizations/{org_id}/subscription", json={"plan_id": plan["id"]})

    resp = owner.get(f"{API}/dashboard/overview", params={"start": "2020-01-01"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # Clamped to the plan window instead of refused, and never inverted.
    assert body["period"]["start"] <= body["period"]["end"]
    assert body["period"]["start"] > "2020-01-01"

    # Without a retention limit the same request is still refused for being too long.
    unlimited = _plan(admin, name="Unlimited", history_retention_days=None)
    admin.put(
        f"{API}/platform/organizations/{org_id}/subscription", json={"plan_id": unlimited["id"]}
    )
    assert owner.get(f"{API}/dashboard/overview", params={"start": "2020-01-01"}).status_code == 400
