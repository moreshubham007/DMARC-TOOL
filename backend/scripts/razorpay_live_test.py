"""Live end-to-end test of Razorpay payments against the running dev stack.

Repeats the manual check from 2026-12-05 (DEVELOPMENT.md, "Razorpay payments"): a
throwaway owner buys a temporary ₹1 plan through the real Razorpay Checkout in TEST mode
(Netbanking, then Razorpay's mock bank page, then "Success"). It then checks that

- the app accepted Razorpay's real signature and activated the plan for one month,
- the `payments` row is paid and carries Razorpay's payment id,
- Razorpay itself reports the payment as captured (the app relies on auto-capture).

Everything it creates (user, organization, plan, payment, subscription) is deleted at
the end, pass or fail. It refuses to run with live keys or with APP_ENV=production.

Needs: the API and the frontend (FRONTEND_BASE_URL) running against the dev database,
Razorpay TEST keys in .env, and the agent-browser CLI
(`npm i -g agent-browser && agent-browser install`).

    cd backend && python -m scripts.razorpay_live_test

Takes two to three minutes; exit code 0 means it passed. It drives Razorpay's own Checkout, so a
change to that UI (the "Mobile number" field, "Netbanking", the bank names, the mock
bank's "Success" button) breaks it. On failure it saves a screenshot and prints the path.
"""

import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TypeVar

import httpx
from sqlalchemy import delete, select

from app.core.config import get_settings
from app.database.models import (
    Organization,
    OrganizationMember,
    Payment,
    Plan,
    Subscription,
    User,
)
from app.database.models.enums import (
    BillingInterval,
    PaymentStatus,
    PlanStatus,
    SubscriptionStatus,
)
from app.database.session import get_sessionmaker
from app.services import auth_service, org_service, razorpay
from app.services.errors import ServiceError

PRICE_MINOR = 100  # ₹1, Razorpay's minimum order
# Razorpay's own sample contact; Checkout rejects obvious dummies such as 9876543210.
TEST_CONTACT = "9000090000"
# Test-mode Netbanking banks; the first one Razorpay is not flagging as down is used.
TEST_BANKS = ("Kotak Mahindra Bank", "Axis Bank", "Canara Bank")
STEP_TIMEOUT_SECONDS = 45

T = TypeVar("T")


class Failed(Exception):
    """A check failed; the message says which."""


@dataclass
class Created:
    """Ids of everything this run created, so cleanup touches nothing else."""

    user_id: uuid.UUID | None = None
    organization_id: uuid.UUID | None = None
    plan_id: uuid.UUID | None = None


def step(text: str) -> None:
    print(f"- {text}", flush=True)


def poll(what: str, probe: Callable[[], T | None]) -> T:
    deadline = time.monotonic() + STEP_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        try:
            value = probe()
        except Failed:  # e.g. a snapshot taken while the page was replacing its document
            value = None
        if value:
            return value
        time.sleep(1)
    raise Failed(f"timed out after {STEP_TIMEOUT_SECONDS}s waiting for {what}")


def ref(snapshot: str, pattern: str) -> str | None:
    """The ref (@eN) of the first snapshot line matching `pattern`."""
    for line in snapshot.splitlines():
        if re.search(pattern, line) and (found := re.search(r"\bref=(e\d+)", line)):
            return "@" + found.group(1)
    return None


def ref_inside(snapshot: str, container: str, pattern: str) -> str | None:
    """Like ref(), but only among the lines nested under the first `container` line."""
    lines = snapshot.splitlines()
    for i, line in enumerate(lines):
        if re.search(container, line):
            depth = len(line) - len(line.lstrip())
            nested = []
            for child in lines[i + 1 :]:
                if len(child) - len(child.lstrip()) <= depth:
                    break
                nested.append(child)
            return ref("\n".join(nested), pattern)
    return None


def tab_id(listing: str, url_part: str) -> str | None:
    for line in listing.splitlines():
        if url_part in line and (found := re.search(r"\[(t\d+)\]", line)):
            return found.group(1)
    return None


class Browser:
    """agent-browser in a fresh, headless session (no saved cookies, nothing remembered)."""

    def __init__(self, suffix: str) -> None:
        exe = shutil.which("agent-browser")
        if exe is None:
            raise Failed("agent-browser is not installed: npm i -g agent-browser")
        self.exe = exe
        self.session = f"razorpay-e2e-{suffix}"

    def run(self, *args: str) -> str:
        # Arguments are refs, URLs and [A-Za-z0-9_-] text only: on Windows the CLI is a .cmd
        # shim, and cmd.exe would interpret characters such as & | < > ^ %.
        result = subprocess.run(  # noqa: S603 - fixed CLI, args built by this script only
            [self.exe, "--session", self.session, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()[:300]
            raise Failed(f"agent-browser {args[0]} failed: {detail}")
        return result.stdout

    def snapshot(self) -> str:
        return self.run("snapshot")

    def find(self, what: str, pattern: str) -> str:
        return poll(what, lambda: ref(self.snapshot(), pattern))

    def screenshot(self, path: Path) -> bool:
        try:
            self.run("screenshot", str(path))
        except Failed:
            return False
        return True

    def close(self) -> None:
        try:
            self.run("close")
        except Failed:
            pass


def create_fixtures(created: Created, suffix: str) -> tuple[str, str, str]:
    """A verified owner with an organization, and an active ₹1 plan. Returns
    (email, password, plan name)."""
    email = f"razorpay-e2e-{suffix}@example.com"
    password = secrets.token_urlsafe(18)  # [A-Za-z0-9_-]: safe to pass to the CLI
    name = f"Razorpay E2E {suffix}"
    with get_sessionmaker()() as db:
        auth_service.register(db, email=email, password=password, full_name="Razorpay E2E")
        user = db.scalars(select(User).where(User.email == email)).one()
        user.email_verified_at = datetime.now(UTC)
        organization = org_service.create_organization(db, name=name, owner=user)
        plan = Plan(
            name=name,
            slug=f"razorpay-e2e-{suffix}",
            price_inr_minor=PRICE_MINOR,  # INR only, so the page shows rupees
            interval=BillingInterval.MONTHLY,
            status=PlanStatus.ACTIVE,  # customers can only buy active plans
        )
        db.add(plan)
        db.commit()
        created.user_id, created.organization_id, created.plan_id = (
            user.id,
            organization.id,
            plan.id,
        )
    return email, password, name


def remove_fixtures(created: Created) -> None:
    """Delete exactly what create_fixtures and the purchase made. Payments are RESTRICT
    by design (financial records), so they go first."""
    with get_sessionmaker()() as db:
        if created.organization_id:
            org_id = created.organization_id
            db.execute(delete(Payment).where(Payment.organization_id == org_id))
            db.execute(delete(Subscription).where(Subscription.organization_id == org_id))
            db.execute(
                delete(OrganizationMember).where(OrganizationMember.organization_id == org_id)
            )
            db.execute(delete(Organization).where(Organization.id == org_id))
        if created.user_id:
            # Sessions and tokens cascade; audit_logs.actor_user_id is set null.
            db.execute(delete(User).where(User.id == created.user_id))
        if created.plan_id:
            db.execute(delete(Plan).where(Plan.id == created.plan_id))
        db.commit()


def pay_in_browser(browser: Browser, frontend: str, email: str, password: str, plan: str) -> None:
    step("Sign in as the throwaway owner")
    browser.run("open", f"{frontend}/login?next=/settings/billing")
    browser.run("fill", browser.find("the sign-in form", r'textbox "Email"'), "--", email)
    browser.run("fill", browser.find("the password field", r'textbox "Password"'), "--", password)
    browser.run("click", browser.find("the Sign in button", r'button "Sign in"'))

    step("Choose the plan and open Razorpay Checkout")
    choose = poll(
        "the plan on Settings -> Billing",
        lambda: ref_inside(
            browser.snapshot(), rf'listitem "{re.escape(plan)}"', r'button "Choose"'
        ),
    )
    browser.run("click", choose)
    browser.run("click", browser.find("the price quote", r'button "Pay '))

    step("Give Razorpay a contact number and pick Netbanking")

    def checkout_screen() -> str | None:
        snapshot = browser.snapshot()
        if ref(snapshot, r'button "Netbanking'):
            return "methods"  # Razorpay already has a contact for this browser
        return "contact" if ref(snapshot, r'textbox "Mobile number"') else None

    if poll("Razorpay Checkout to open", checkout_screen) == "contact":
        browser.run("focus", browser.find("the mobile number field", r'textbox "Mobile number"'))
        browser.run("press", "Control+a")
        browser.run("press", "Backspace")
        browser.run("keyboard", "type", TEST_CONTACT)  # Checkout ignores a programmatic fill
        browser.run("click", browser.find("the Continue button", r'button "Continue"'))
    browser.run("click", browser.find("Razorpay's payment methods", r'button "Netbanking'))

    def usable_bank() -> str | None:
        lines = browser.snapshot().splitlines()
        for bank in TEST_BANKS:
            for line in lines:
                if f'radio "{bank}' in line and "facing issues" not in line:
                    return ref(line, r"radio")
        return None

    app_tab = tab_id(browser.run("tab"), frontend) or "t1"
    browser.run("click", poll("a bank that is up", usable_bank))  # opens the mock bank tab

    step("Approve the payment on Razorpay's mock bank page")
    browser.run(
        "tab", poll("the mock bank page", lambda: tab_id(browser.run("tab"), "/mocksharp/"))
    )
    success = browser.find("the mock bank's Success button", r'button "Success"')
    try:
        browser.run("click", success)
    except Failed:
        pass  # the bank tab closes itself as it redirects; the result is checked below
    browser.run("tab", app_tab)

    step("See the plan become active on the page")
    # Not the "Payment received" toast: it disappears after a few seconds. The card only
    # says "Paid until" once the payment was verified and the subscription reloaded.
    poll('"Paid until" on the current plan', lambda: "Paid until" in browser.snapshot() or None)


def check_our_records(created: Created) -> tuple[str, str]:
    """Returns (Razorpay payment id, order id) from our payments row."""
    step("Check the payment and subscription in the database")
    with get_sessionmaker()() as db:
        payments = db.scalars(
            select(Payment).where(Payment.organization_id == created.organization_id)
        ).all()
        if len(payments) != 1:
            raise Failed(f"expected one payment row, found {len(payments)}")
        payment = payments[0]
        if payment.status != PaymentStatus.PAID or not payment.razorpay_payment_id:
            raise Failed(f"payment row is {payment.status.value}, not paid")
        if payment.amount_minor != PRICE_MINOR or payment.currency != "INR":
            raise Failed(f"payment row is {payment.amount_minor} {payment.currency}")
        subscription = db.scalars(
            select(Subscription).where(Subscription.organization_id == created.organization_id)
        ).one_or_none()
        if (
            subscription is None
            or subscription.plan_id != created.plan_id
            or subscription.status != SubscriptionStatus.ACTIVE
            or subscription.current_period_start is None
            or subscription.current_period_end is None
        ):
            raise Failed("the organization is not on the purchased plan")
        length = subscription.current_period_end - subscription.current_period_start
        if not timedelta(days=28) <= length <= timedelta(days=31):
            raise Failed(f"the paid period is {length}, not one month")
        return payment.razorpay_payment_id, payment.razorpay_order_id


def check_captured_at_razorpay(payment_id: str, order_id: str) -> None:
    step("Check Razorpay reports the payment as captured")
    settings = get_settings()
    auth = (settings.razorpay_key_id, settings.razorpay_key_secret.get_secret_value())

    last = ["no answer"]

    def fetch() -> dict[str, object] | None:
        try:
            resp = httpx.get(
                f"https://api.razorpay.com/v1/payments/{payment_id}", auth=auth, timeout=15
            )
        except httpx.HTTPError as exc:
            last[0] = f"network error: {exc}"
            return None
        if resp.status_code != 200:
            last[0] = f"HTTP {resp.status_code}"
            return None
        data: dict[str, object] = resp.json()
        last[0] = f"status {data.get('status')!r}"
        return data if data.get("status") == "captured" else None

    try:
        data = poll("Razorpay to capture the payment", fetch)
    except Failed as exc:
        hint = ""
        if "authorized" in last[0]:
            hint = (
                " Turn on automatic capture (Razorpay Dashboard -> Account & Settings ->"
                " Payment capture): the app does not capture payments itself."
            )
        raise Failed(f"Razorpay never reported it captured ({last[0]}).{hint}") from exc
    if data.get("order_id") != order_id or data.get("amount") != PRICE_MINOR:
        raise Failed("Razorpay's record of the payment does not match ours")


def main() -> int:
    settings = get_settings()
    if settings.is_production:
        print("Refusing to run with APP_ENV=production.")
        return 2
    if not settings.razorpay_key_id.startswith("rzp_test_"):
        print("Refusing to run: RAZORPAY_KEY_ID is not a test key (rzp_test_...).")
        return 2
    frontend = settings.frontend_base_url.rstrip("/")
    try:
        httpx.get(f"{frontend}/login", timeout=10)
    except httpx.HTTPError:
        print(f"The frontend is not answering at {frontend}. Start the dev servers first.")
        return 2

    suffix = secrets.token_hex(4)
    step("Razorpay accepts the keys (creates an INR 1 test order)")
    try:
        razorpay.create_order(
            amount_minor=PRICE_MINOR,
            currency="INR",
            receipt=f"e2e-{suffix}",
            notes={"purpose": "razorpay_live_test"},
        )
    except ServiceError as exc:
        print(f"FAILED: {exc}")
        return 1

    created = Created()
    browser = Browser(suffix)
    try:
        email, password, plan = create_fixtures(created, suffix)
        pay_in_browser(browser, frontend, email, password, plan)
        payment_id, order_id = check_our_records(created)
        check_captured_at_razorpay(payment_id, order_id)
    except Failed as exc:
        shot = Path(tempfile.gettempdir()) / f"razorpay-e2e-{suffix}.png"
        print(f"FAILED: {exc}")
        if browser.screenshot(shot):
            print(f"Screenshot of the browser at the failure: {shot}")
        return 1
    finally:
        browser.close()
        remove_fixtures(created)
        print("- Removed the test user, organization, plan, payment and subscription", flush=True)
    print(f"PASSED: paid INR 1 through Razorpay test mode ({payment_id}), plan active, captured.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
