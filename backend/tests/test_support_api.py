"""Support chat: requests and cases, emails to the team, and replies read back."""

import uuid
from datetime import UTC, datetime, timedelta
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import get_settings
from app.database.models import SupportTicket, User
from app.services import support_service
from app.services.email import OutgoingEmail
from tests.conftest import ApiHarness
from tests.helpers import FakeMailSource

pytestmark = pytest.mark.integration

API = "/api/v1"
TEAM = "support@team.example"
REPLIES = "replies@team.example"


@pytest.fixture(autouse=True)
def support_inbox(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "support_email_address", TEAM)
    monkeypatch.setattr(get_settings(), "support_reply_address", REPLIES)


@pytest.fixture
def customer(api: ApiHarness) -> TestClient:
    return api.signup("owner@acme.example", "Acme")


@pytest.fixture
def admin(api: ApiHarness) -> TestClient:
    client = api.signup("root@platform.example", "Root")
    with api.sessions() as db:
        db.scalars(
            select(User).where(User.email == "root@platform.example")
        ).one().is_platform_admin = True
        db.commit()
    return client


def _open(
    client: TestClient, topic: str = "billing_problem", message: str = "I was charged twice."
) -> dict:  # type: ignore[type-arg]
    resp = client.post(f"{API}/support/tickets", json={"topic": topic, "message": message})
    assert resp.status_code == 201, resp.text
    return resp.json()  # type: ignore[no-any-return]


def _reply(
    subject: str, body: str, sender: str = "agent@team.example", message_id: str | None = None
) -> bytes:
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = REPLIES
    msg["Subject"] = subject
    msg["Message-ID"] = message_id or f"<{uuid.uuid4()}@team.example>"
    msg.set_content(body)
    return msg.as_bytes()


def _tag_from_email(api: ApiHarness) -> str:
    [email] = api.mailer.to(TEAM)[-1:]
    return email.subject.split("]")[0] + "]"


def test_the_topic_decides_request_or_case(api: ApiHarness, customer: TestClient) -> None:
    question = _open(customer, "question", "How do I add a member?")
    case = _open(customer, "something_broken", "The dashboard is empty.")
    assert question["reference"].startswith("REQ-") and question["kind"] == "request"
    assert case["reference"].startswith("CASE-") and case["kind"] == "case"
    assert question["reference"][4:] != case["reference"][5:]  # one number sequence

    assert case["status"] == "waiting" and not case["overdue"]
    due = datetime.fromisoformat(case["reply_due_at"]) - datetime.fromisoformat(case["created_at"])
    assert timedelta(hours=3, minutes=59) < due <= timedelta(hours=4, minutes=1)
    assert [m["author"] for m in case["messages"]] == ["customer"]

    email = api.mailer.to(TEAM)[-1]
    assert (
        email.subject.startswith(f"[{case['reference']} #")
        and "Something is broken" in email.subject
    )
    assert email.reply_to == REPLIES
    assert "The dashboard is empty." in email.body and "owner@acme.example" in email.body


def test_support_email_replies_appear_in_the_chat(api: ApiHarness, customer: TestClient) -> None:
    ticket = _open(customer)
    tag = _tag_from_email(api)
    source = FakeMailSource()
    reply = (
        "We refunded the second charge.\n\n"
        "On Sat, 5 Dec 2026, DMARC <no-reply@example-saas.com>\nwrote:\n> I was charged twice."
    )
    source.add(1, _reply(f"Re: {tag} Billing problem", reply, message_id="<r1@team.example>"))
    source.add(
        2, _reply(f"Re: {tag} Billing problem", reply, message_id="<r1@team.example>")
    )  # read twice
    source.add(3, _reply("Re: [CASE-999999 #000000000000] hello", "Spoofed"))  # wrong tag
    source.add(
        4, _reply(f"{tag} Billing problem", "our own copy", sender=get_settings().smtp_from_address)
    )
    source.add(5, _reply(f"Re: {tag[:-14]} #0123456789ab] Billing problem", "Guessed tag"))

    assert support_service.read_replies(source, api.sessions) == 1
    assert source.processed == {1, 2, 3, 4, 5}

    seen = customer.get(f"{API}/support/tickets/{ticket['id']}").json()
    assert [(m["author"], m["body"]) for m in seen["messages"]] == [
        ("customer", "I was charged twice."),
        ("support", "We refunded the second charge."),
    ]
    assert (seen["status"], seen["reply_due_at"]) == ("answered", None)

    # Writing again restarts the reply clock and emails the team again.
    again = customer.post(
        f"{API}/support/tickets/{ticket['id']}/messages", json={"message": "Thanks!"}
    )
    assert again.status_code == 200 and again.json()["status"] == "waiting"
    assert again.json()["reply_due_at"] is not None
    assert api.mailer.to(TEAM)[-1].body.count("Thanks!") == 1


def test_customers_only_see_their_own_conversations(api: ApiHarness, customer: TestClient) -> None:
    ticket = _open(customer)
    other = api.signup("someone@beta.example", "Beta")
    assert other.get(f"{API}/support/tickets").json() == []
    assert other.get(f"{API}/support/tickets/{ticket['id']}").status_code == 404
    resp = other.post(f"{API}/support/tickets/{ticket['id']}/messages", json={"message": "hi"})
    assert resp.status_code == 404
    assert [t["id"] for t in customer.get(f"{API}/support/tickets").json()] == [ticket["id"]]
    assert (
        customer.post(
            f"{API}/support/tickets", json={"topic": "question", "message": "   "}
        ).status_code
        == 400
    )
    assert (
        customer.post(
            f"{API}/support/tickets", json={"topic": "gossip", "message": "x"}
        ).status_code
        == 422
    )


def test_overdue_tickets_are_flagged_and_reminded_once(
    api: ApiHarness, customer: TestClient, admin: TestClient
) -> None:
    ticket = _open(customer)
    sent: list[OutgoingEmail] = []
    later = datetime.now(UTC) + timedelta(hours=5)
    with api.sessions() as db:
        assert support_service.send_overdue_reminders(db, sent.append, now=datetime.now(UTC)) == 0
        assert support_service.send_overdue_reminders(db, sent.append, now=later) == 1
        assert support_service.send_overdue_reminders(db, sent.append, now=later) == 0
        db.scalars(select(SupportTicket)).one().reply_due_at = datetime.now(UTC) - timedelta(
            minutes=1
        )
        db.commit()
    assert (
        sent[0].to == TEAM
        and "Overdue" in sent[0].subject
        and ticket["reference"] in sent[0].subject
    )

    [row] = admin.get(f"{API}/platform/support/tickets").json()
    assert (row["reference"], row["overdue"], row["requester_email"], row["organization_name"]) == (
        ticket["reference"],
        True,
        "owner@acme.example",
        "Acme",
    )
    assert customer.get(f"{API}/support/tickets").json()[0]["overdue"] is True


def test_platform_admin_reads_and_closes_conversations(
    customer: TestClient, admin: TestClient
) -> None:
    ticket = _open(customer)
    assert customer.get(f"{API}/platform/support/tickets").status_code == 403
    detail = admin.get(f"{API}/platform/support/tickets/{ticket['id']}").json()
    assert detail["messages"][0]["body"] == "I was charged twice."

    closed = admin.post(f"{API}/platform/support/tickets/{ticket['id']}/close").json()
    assert (closed["status"], closed["reply_due_at"]) == ("closed", None)
    assert admin.get(f"{API}/platform/support/tickets").json() == []
    assert len(admin.get(f"{API}/platform/support/tickets?include_closed=true").json()) == 1


def test_nothing_is_emailed_without_a_support_address(
    api: ApiHarness, customer: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "support_email_address", "")
    _open(customer)
    assert api.mailer.to(TEAM) == []


def _parse(raw: bytes) -> EmailMessage:
    message = BytesParser(policy=policy.default).parsebytes(raw)
    assert isinstance(message, EmailMessage)
    return message


def test_reply_text_drops_the_quoted_original() -> None:
    outlook = _reply(
        "x", "Done.\nCheers\n________________________________\nFrom: DMARC\nSent: today"
    )
    assert support_service.reply_text(_parse(outlook)) == "Done.\nCheers"

    msg = EmailMessage()
    msg["Subject"] = "x"
    msg.set_content(
        "<p>Hello &amp; welcome</p><div>Line two</div><blockquote>> old</blockquote>",
        subtype="html",
    )
    assert support_service.reply_text(_parse(msg.as_bytes())) == "Hello & welcome\nLine two"
