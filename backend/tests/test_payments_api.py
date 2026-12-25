"""Customer checkout through Razorpay: quote, pay, confirm, webhook, prorated switching.

Razorpay's network call (create_order) is faked; the signatures are real HMACs computed
with test secrets, so verification runs exactly as in production.
"""

import hashlib
import hmac
import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select

from app.core.config import get_settings
from app.database.models import (
    Discount,
    OrganizationMember,
    Payment,
    Subscription,
    User,
)
from app.database.models.enums import MemberRole, PaymentStatus
from app.services import razorpay
from app.services.payment_service import add_months
from tests.conftest import ApiHarness

pytestmark = pytest.mark.integration

API = "/api/v1"
KEY_SECRET = "test_key_secret"
WEBHOOK_SECRET = "test_webhook_secret"


class FakeRazorpay:
    def __init__(self) -> None:
        self.orders: list[dict[str, object]] = []

    def create_order(
        self, *, amount_minor: int, currency: str, receipt: str, notes: dict[str, str]
    ) -> str:
        self.orders.append({"amount": amount_minor, "currency": currency, "receipt": receipt})
        return f"order_test_{len(self.orders)}"


@pytest.fixture
def gateway(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeRazorpay]:
    settings = get_settings()
    monkeypatch.setattr(settings, "razorpay_key_id", "rzp_test_key")
    monkeypatch.setattr(settings, "razorpay_key_secret", SecretStr(KEY_SECRET))
    monkeypatch.setattr(settings, "razorpay_webhook_secret", SecretStr(WEBHOOK_SECRET))
    fake = FakeRazorpay()
    monkeypatch.setattr(razorpay, "create_order", fake.create_order)
    yield fake


def _sign(message: bytes, secret: str) -> str:
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


@pytest.fixture
def admin(api: ApiHarness) -> TestClient:
    client = api.signup("root@platform.example", "Root")
    with api.sessions() as db:
        user = db.scalars(select(User).where(User.email == "root@platform.example")).one()
        user.is_platform_admin = True
        db.commit()
    return client


@pytest.fixture
def owner(api: ApiHarness) -> TestClient:
    return api.signup("owner@acme.example", "Acme")


def _plan(admin: TestClient, name: str, price: int, **over: object) -> dict:  # type: ignore[type-arg]
    body = {"name": name, "prices": {"INR": price}, "interval": "monthly", "status": "active"}
    body |= over
    resp = admin.post(f"{API}/platform/billing/plans", json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()  # type: ignore[no-any-return]


def _pay(  # type: ignore[type-arg]
    client: TestClient, plan_id: str, code: str | None = None, currency: str = "INR"
) -> dict:
    """Checkout and confirm as the browser would after a successful Razorpay payment."""
    out = client.post(
        f"{API}/billing/checkout",
        json={"plan_id": plan_id, "currency": currency, "discount_code": code},
    ).json()
    assert out["status"] == "payment_required", out
    order_id = out["order"]["order_id"]
    payment_id = f"pay_{uuid.uuid4().hex[:14]}"
    resp = client.post(
        f"{API}/billing/checkout/confirm",
        json={
            "razorpay_order_id": order_id,
            "razorpay_payment_id": payment_id,
            "razorpay_signature": _sign(f"{order_id}|{payment_id}".encode(), KEY_SECRET),
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()  # type: ignore[no-any-return]


def _set_period(api: ApiHarness, *, used: timedelta, left: timedelta) -> None:
    """Move the current paid period so that `used` has passed and `left` remains."""
    now = datetime.now(UTC)
    with api.sessions() as db:
        sub = db.scalars(select(Subscription)).one()
        sub.current_period_start = now - used
        sub.current_period_end = now + left
        db.commit()


# --------------------------------------------------------------------------- paying


def test_owner_buys_a_plan_and_payment_is_verified(
    owner: TestClient, admin: TestClient, gateway: FakeRazorpay, api: ApiHarness
) -> None:
    pro = _plan(admin, "Pro", 99900)

    quote = owner.get(
        f"{API}/billing/quote", params={"plan_id": pro["id"], "currency": "INR"}
    ).json()
    assert (quote["price_minor"], quote["credit_minor"], quote["due_minor"]) == (99900, 0, 99900)

    out = owner.post(
        f"{API}/billing/checkout", json={"plan_id": pro["id"], "currency": "INR"}
    ).json()
    assert out["status"] == "payment_required"
    assert out["order"] == {
        "key_id": "rzp_test_key",  # public key only; the secret never leaves the server
        "order_id": "order_test_1",
        "amount_minor": 99900,
        "currency": "INR",
    }
    assert gateway.orders[0]["amount"] == 99900  # the server, not the browser, sets it

    # Nothing changes until the payment is verified.
    assert owner.get(f"{API}/billing/subscription").json()["plan"] is None
    forged = {
        "razorpay_order_id": "order_test_1",
        "razorpay_payment_id": "pay_forged",
        "razorpay_signature": "0" * 64,
    }
    assert owner.post(f"{API}/billing/checkout/confirm", json=forged).status_code == 400
    assert owner.get(f"{API}/billing/subscription").json()["plan"] is None

    signed = forged | {"razorpay_signature": _sign(b"order_test_1|pay_forged", KEY_SECRET)}
    sub = owner.post(f"{API}/billing/checkout/confirm", json=signed).json()
    assert sub["plan"]["name"] == "Pro" and sub["status"] == "active"
    end = datetime.fromisoformat(sub["current_period_end"])
    assert timedelta(days=28) <= end - datetime.now(UTC) <= timedelta(days=31)

    # Confirming again (or the webhook arriving later) changes nothing.
    assert owner.post(f"{API}/billing/checkout/confirm", json=signed).status_code == 200
    with api.sessions() as db:
        payment = db.scalars(select(Payment)).one()
        assert payment.status == PaymentStatus.PAID
        assert payment.razorpay_payment_id == "pay_forged"
        again = db.scalars(select(Subscription)).one()
        assert again.current_period_end == end  # not extended by the duplicate


def test_only_the_owner_manages_billing(
    owner: TestClient, admin: TestClient, gateway: FakeRazorpay, api: ApiHarness
) -> None:
    pro = _plan(admin, "Pro", 99900)
    with api.sessions() as db:
        member = db.scalars(
            select(OrganizationMember)
            .join(User, User.id == OrganizationMember.user_id)
            .where(User.email == "owner@acme.example")
        ).one()
        member.role = MemberRole.ADMIN
        db.commit()
    assert (
        owner.get(
            f"{API}/billing/quote", params={"plan_id": pro["id"], "currency": "INR"}
        ).status_code
        == 403
    )
    assert (
        owner.post(
            f"{API}/billing/checkout", json={"plan_id": pro["id"], "currency": "INR"}
        ).status_code
        == 403
    )
    assert owner.get(f"{API}/billing/subscription").status_code == 200  # can still look
    assert gateway.orders == []


def test_free_plan_switches_without_payment(
    owner: TestClient, admin: TestClient, gateway: FakeRazorpay, api: ApiHarness
) -> None:
    free = _plan(admin, "Free", 0, max_domains=1)
    admin.post(
        f"{API}/platform/billing/discounts",
        json={"code": "HALF", "type": "percentage", "percent_off_bp": 5000},
    )
    body = {"plan_id": free["id"], "currency": "INR", "discount_code": "HALF"}
    assert owner.get(f"{API}/billing/quote", params=body).json()["discount_code"] is None
    out = owner.post(f"{API}/billing/checkout", json=body).json()
    assert out["status"] == "switched" and out["order"] is None
    assert gateway.orders == []
    sub = owner.get(f"{API}/billing/subscription").json()
    assert sub["plan"]["name"] == "Free" and sub["current_period_end"] is None
    assert sub["usage"]["domains_limit"] == 1
    with api.sessions() as db:  # a free plan doesn't use up the code
        assert db.scalars(select(Discount)).one().times_redeemed == 0


def test_customers_cannot_buy_hidden_plans(owner: TestClient, admin: TestClient) -> None:
    draft = _plan(admin, "Secret", 1000, status="draft")
    assert (
        owner.post(
            f"{API}/billing/checkout", json={"plan_id": draft["id"], "currency": "INR"}
        ).status_code
        == 404
    )
    unknown = str(uuid.uuid4())
    assert (
        owner.get(
            f"{API}/billing/quote", params={"plan_id": unknown, "currency": "INR"}
        ).status_code
        == 404
    )


def test_paid_plans_need_razorpay_keys_but_free_plans_do_not(
    owner: TestClient, admin: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "razorpay_key_id", "")
    pro = _plan(admin, "Pro", 99900)
    free = _plan(admin, "Free", 0)
    resp = owner.post(f"{API}/billing/checkout", json={"plan_id": pro["id"], "currency": "INR"})
    assert resp.status_code == 503
    assert "not set up" in resp.json()["detail"]
    assert (
        owner.post(
            f"{API}/billing/checkout", json={"plan_id": free["id"], "currency": "INR"}
        ).status_code
        == 200
    )


def test_another_organization_cannot_confirm_my_order(
    owner: TestClient, admin: TestClient, gateway: FakeRazorpay, api: ApiHarness
) -> None:
    pro = _plan(admin, "Pro", 99900)
    owner.post(f"{API}/billing/checkout", json={"plan_id": pro["id"], "currency": "INR"})
    other = api.signup("eve@evil.example", "Evil")
    stolen = {
        "razorpay_order_id": "order_test_1",
        "razorpay_payment_id": "pay_x",
        "razorpay_signature": _sign(b"order_test_1|pay_x", KEY_SECRET),
    }
    assert other.post(f"{API}/billing/checkout/confirm", json=stolen).status_code == 404
    assert owner.get(f"{API}/billing/subscription").json()["plan"] is None


# --------------------------------------------------------------------------- webhook


def _webhook(
    api: ApiHarness, event: str, order_id: str, amount: int, *, secret: str = WEBHOOK_SECRET
) -> int:
    body = json.dumps(
        {
            "event": event,
            "payload": {
                "payment": {
                    "entity": {
                        "id": "pay_hook",
                        "order_id": order_id,
                        "amount": amount,
                        "currency": "INR",
                    }
                }
            },
        }
    ).encode()
    client = api.client()  # no session, no CSRF: Razorpay is not a signed-in user
    resp = client.post(
        f"{API}/billing/razorpay/webhook",
        content=body,
        headers={"X-Razorpay-Signature": _sign(body, secret), "Content-Type": "application/json"},
    )
    return resp.status_code


def test_webhook_activates_the_plan_when_the_tab_was_closed(
    owner: TestClient, admin: TestClient, gateway: FakeRazorpay, api: ApiHarness
) -> None:
    pro = _plan(admin, "Pro", 99900)
    owner.post(f"{API}/billing/checkout", json={"plan_id": pro["id"], "currency": "INR"})

    assert _webhook(api, "payment.captured", "order_test_1", 99900, secret="wrong") == 400
    assert owner.get(f"{API}/billing/subscription").json()["plan"] is None

    assert _webhook(api, "payment.captured", "order_test_1", 99900) == 200
    assert owner.get(f"{API}/billing/subscription").json()["plan"]["name"] == "Pro"
    # Razorpay retries and sends order.paid too: still one paid payment.
    assert _webhook(api, "order.paid", "order_test_1", 99900) == 200
    with api.sessions() as db:
        assert [p.status for p in db.scalars(select(Payment))] == [PaymentStatus.PAID]


def test_webhook_ignores_a_mismatched_amount_and_unknown_orders(
    owner: TestClient, admin: TestClient, gateway: FakeRazorpay, api: ApiHarness
) -> None:
    pro = _plan(admin, "Pro", 99900)
    owner.post(f"{API}/billing/checkout", json={"plan_id": pro["id"], "currency": "INR"})
    assert _webhook(api, "payment.captured", "order_test_1", 100) == 200
    assert _webhook(api, "payment.captured", "order_not_ours", 99900) == 200
    assert owner.get(f"{API}/billing/subscription").json()["plan"] is None

    # A failed attempt is recorded, and a later successful retry still activates.
    assert _webhook(api, "payment.failed", "order_test_1", 99900) == 200
    with api.sessions() as db:
        assert db.scalars(select(Payment)).one().status == PaymentStatus.FAILED
    assert _webhook(api, "payment.captured", "order_test_1", 99900) == 200
    assert owner.get(f"{API}/billing/subscription").json()["plan"]["name"] == "Pro"


# --------------------------------------------------------------------------- switching


def test_upgrade_is_charged_less_the_unused_time(
    owner: TestClient, admin: TestClient, gateway: FakeRazorpay, api: ApiHarness
) -> None:
    basic = _plan(admin, "Basic", 10000)
    pro = _plan(admin, "Pro", 99900)
    _pay(owner, basic["id"])
    _set_period(api, used=timedelta(days=15), left=timedelta(days=15))  # half used

    quote = owner.get(
        f"{API}/billing/quote", params={"plan_id": pro["id"], "currency": "INR"}
    ).json()
    assert 4999 <= quote["credit_minor"] <= 5000  # half of ₹100, floored
    assert quote["due_minor"] == 99900 - quote["credit_minor"]

    sub = _pay(owner, pro["id"])
    assert sub["plan"]["name"] == "Pro"
    assert gateway.orders[-1]["amount"] == quote["due_minor"]
    end = datetime.fromisoformat(sub["current_period_end"])
    # Paid + credit = one full Pro period: a normal month, not more, not less.
    assert timedelta(days=27) <= end - datetime.now(UTC) <= timedelta(days=31)


def test_downgrade_credit_buys_a_longer_period_instead_of_being_lost(
    owner: TestClient, admin: TestClient, gateway: FakeRazorpay
) -> None:
    pro = _plan(admin, "Pro", 99900)
    basic = _plan(admin, "Basic", 10000)
    _pay(owner, pro["id"])  # a full Pro month left: worth ~₹999

    out = owner.post(
        f"{API}/billing/checkout", json={"plan_id": basic["id"], "currency": "INR"}
    ).json()
    assert out["status"] == "switched"  # credit covers it; nothing to pay
    assert len(gateway.orders) == 1  # only the original Pro order
    sub = owner.get(f"{API}/billing/subscription").json()
    assert sub["plan"]["name"] == "Basic"
    end = datetime.fromisoformat(sub["current_period_end"])
    # ~₹999 of credit / ₹100 a month = ~10 months of Basic.
    assert timedelta(days=280) <= end - datetime.now(UTC) <= timedelta(days=310)


def test_customer_pays_in_the_currency_they_choose(
    owner: TestClient, admin: TestClient, gateway: FakeRazorpay
) -> None:
    pro = _plan(admin, "Pro", 0, prices={"INR": 99900, "USD": 1200})  # ₹999 or $12
    sub = _pay(owner, pro["id"], currency="USD")
    assert gateway.orders[-1]["amount"] == 1200 and gateway.orders[-1]["currency"] == "USD"
    assert sub["currency"] == "USD" and sub["current_period_end"] is not None

    rupees_only = _plan(admin, "Rupees only", 10000)
    resp = owner.post(
        f"{API}/billing/checkout", json={"plan_id": rupees_only["id"], "currency": "USD"}
    )
    assert resp.status_code == 400 and "not sold in USD" in resp.json()["detail"]


def test_no_credit_across_currencies(
    owner: TestClient, admin: TestClient, gateway: FakeRazorpay
) -> None:
    """No exchange rates: time paid for in rupees is credited only to a rupee payment."""
    pro = _plan(admin, "Pro", 0, prices={"INR": 99900, "USD": 1200})
    _pay(owner, pro["id"])  # in rupees
    quote = lambda currency: owner.get(  # noqa: E731
        f"{API}/billing/quote", params={"plan_id": pro["id"], "currency": currency}
    ).json()
    assert (quote("USD")["credit_minor"], quote("USD")["due_minor"]) == (0, 1200)
    assert quote("INR")["credit_minor"] > 0


def test_a_discount_reduces_the_charge_and_counts_its_use(
    owner: TestClient, admin: TestClient, gateway: FakeRazorpay, api: ApiHarness
) -> None:
    pro = _plan(admin, "Pro", 99900)
    admin.post(
        f"{API}/platform/billing/discounts",
        json={"code": "HALF", "type": "percentage", "percent_off_bp": 5000},
    )
    quote = owner.get(
        f"{API}/billing/quote",
        params={"plan_id": pro["id"], "currency": "INR", "discount_code": "half"},
    ).json()
    assert (quote["due_minor"], quote["discount_code"]) == (49950, "HALF")
    bad = owner.get(
        f"{API}/billing/quote",
        params={"plan_id": pro["id"], "currency": "INR", "discount_code": "NOPE"},
    )
    assert bad.status_code == 404

    _pay(owner, pro["id"], code="HALF")
    assert gateway.orders[0]["amount"] == 49950
    with api.sessions() as db:
        assert db.scalars(select(Discount)).one().times_redeemed == 1


# --------------------------------------------------------------------------- records


def test_payment_history_blocks_deleting_the_plan_and_organization(
    owner: TestClient, admin: TestClient, gateway: FakeRazorpay, api: ApiHarness
) -> None:
    pro = _plan(admin, "Pro", 99900)
    other = _plan(admin, "Other", 0)
    _pay(owner, pro["id"])
    org_id = admin.get(f"{API}/platform/organizations", params={"search": "acme"}).json()["items"][
        0
    ]["id"]
    admin.put(
        f"{API}/platform/organizations/{org_id}/subscription",
        json={"plan_id": other["id"], "currency": "INR"},
    )

    resp = admin.delete(f"{API}/platform/billing/plans/{pro['id']}")
    assert resp.status_code == 409 and "paid for this plan" in resp.json()["detail"]
    resp = admin.delete(f"{API}/platform/organizations/{org_id}")
    assert resp.status_code == 409 and "payment history" in resp.json()["detail"]


def test_an_unpaid_order_fixes_the_plan_interval(
    owner: TestClient, admin: TestClient, gateway: FakeRazorpay
) -> None:
    """The order is for a month: had the plan become yearly before the customer paid, the
    payment would buy a year. No one is subscribed yet."""
    pro = _plan(admin, "Pro", 99900)
    out = owner.post(
        f"{API}/billing/checkout", json={"plan_id": pro["id"], "currency": "INR"}
    ).json()
    assert out["status"] == "payment_required"
    resp = admin.patch(f"{API}/platform/billing/plans/{pro['id']}", json={"interval": "yearly"})
    assert resp.status_code == 409


def test_operator_assignment_gives_no_credit(
    owner: TestClient, admin: TestClient, gateway: FakeRazorpay
) -> None:
    pro = _plan(admin, "Pro", 99900)
    org_id = admin.get(f"{API}/platform/organizations", params={"search": "acme"}).json()["items"][
        0
    ]["id"]
    admin.put(
        f"{API}/platform/organizations/{org_id}/subscription",
        json={
            "plan_id": pro["id"],
            "current_period_end": (datetime.now(UTC) + timedelta(days=300)).isoformat(),
        },
    )
    quote = owner.get(
        f"{API}/billing/quote", params={"plan_id": pro["id"], "currency": "INR"}
    ).json()
    assert quote["credit_minor"] == 0  # a granted period was not paid for


def test_paid_plans_cost_at_least_the_razorpay_minimum(admin: TestClient) -> None:
    for prices in ({"INR": 50}, {"INR": 99900, "USD": 50}):
        resp = admin.post(
            f"{API}/platform/billing/plans",
            json={"name": "Cheap", "prices": prices, "interval": "monthly"},
        )
        assert resp.status_code == 400


def test_add_months_clamps_to_the_end_of_the_month() -> None:
    assert add_months(datetime(2027, 1, 31, tzinfo=UTC), 1) == datetime(2027, 2, 28, tzinfo=UTC)
    assert add_months(datetime(2028, 1, 31, tzinfo=UTC), 1) == datetime(2028, 2, 29, tzinfo=UTC)
    assert add_months(datetime(2027, 12, 15, tzinfo=UTC), 1) == datetime(2028, 1, 15, tzinfo=UTC)
    assert add_months(datetime(2027, 3, 1, tzinfo=UTC), 12) == datetime(2028, 3, 1, tzinfo=UTC)
