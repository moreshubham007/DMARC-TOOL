"""Phase 8 tenant isolation suite: one organization can never see or change another's data.

Routes are enumerated from the app itself, so a new route is covered automatically or
fails `test_every_id_route_is_covered` until it is added here:
- every route taking an object ID is called by another tenant with the victim's IDs;
- every list/summary route is read by another tenant and must not mention the victim;
- every platform route refuses a normal user; every non-public route refuses anonymous.
"""

import json
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database.models import (
    InboxAccount,
    InboxAccountAccess,
    InboxFolder,
    InboxMessage,
    InboxScheduledMail,
    User,
)
from app.database.models.enums import InboxFolderRole, InboxProvider
from tests.conftest import ApiHarness
from tests.test_analytics_api import MAIN_RECORDS, Seeder

pytestmark = pytest.mark.integration

API = "/api/v1"
PARAM = re.compile(r"\{(\w+)\}")
PERIOD = {"start": "2026-03-01", "end": "2026-03-31"}  # when the victim's report is

# Public on purpose: no session needed.
PUBLIC = {
    ("GET", "/api/v1/health"),
    ("GET", "/api/v1/health/ready"),
    ("GET", "/api/v1/auth/register"),  # only the sign-up check's public key
    ("POST", "/api/v1/auth/register"),
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/auth/forgot-password"),
    ("POST", "/api/v1/auth/reset-password"),
    ("POST", "/api/v1/auth/verify-email"),
    ("GET", "/api/v1/billing/plans"),
    ("POST", "/api/v1/billing/razorpay/webhook"),  # authenticated by its signature instead
    # Also where a Microsoft 365 admin lands after approving Inbox Fairy; a sign-in coming
    # back still needs its member's session (tests/test_inbox_microsoft.py).
    ("GET", "/api/v1/inbox/oauth/{provider}/callback"),
}
# Routes with an ID that is not a tenant object.
NOT_TENANT_IDS = {
    ("POST", "/api/v1/announcements/{announcement_id}/acknowledge"),  # platform-wide notice
    # A provider's name; the mailbox, if any, is checked in tests/test_inbox_google.py.
    ("POST", "/api/v1/inbox/oauth/{provider}/start"),
    ("GET", "/api/v1/inbox/oauth/{provider}/callback"),
    ("GET", "/api/v1/inbox/oauth/{provider}/client"),
}
# Reads that hold no tenant data (and need their own query parameters).
NOT_TENANT_READS = {"/api/v1/billing/quote"}
# Bodies that pass validation, so the request reaches the tenant check.
BODIES: dict[tuple[str, str], dict[str, Any]] = {
    ("PATCH", "/api/v1/organizations/current/members/{member_id}"): {"role": "viewer"},
    ("POST", "/api/v1/support/tickets/{ticket_id}/messages"): {"message": "hello"},
    ("PATCH", "/api/v1/inbox/accounts/{account_id}"): {"paused": True},
    ("POST", "/api/v1/inbox/accounts/{account_id}/reconnect"): {
        "imap_host": "imap.example.com",
        "password": "attacker-password",
    },
    ("PUT", "/api/v1/inbox/accounts/{account_id}/access"): {"user_ids": []},
    ("PATCH", "/api/v1/inbox/messages/{message_id}"): {"seen": True},
    ("PUT", "/api/v1/inbox/signatures/{account_id}"): {"html": "<p>attacker</p>"},
    ("PATCH", "/api/v1/inbox/scheduled/{scheduled_id}"): {"send_at": None},
}


def _routes() -> list[tuple[str, str]]:
    from app.main import app

    return sorted(
        (method.upper(), path) for path, ops in app.openapi()["paths"].items() for method in ops
    )


@dataclass
class Victim:
    client: TestClient
    ids: dict[str, str]
    # Strings that must never appear in another tenant's responses.
    secrets: list[str]


@pytest.fixture
def victim(api: ApiHarness) -> Victim:
    client = api.signup("owner@acme.example", "Acme")
    domain_id = client.post(f"{API}/domains", json={"domain": "acme.example"}).json()["domain"][
        "id"
    ]
    seeder = Seeder(api.sessions)
    report_id = seeder.report(seeder.org_id("acme"), domain_id, MAIN_RECORDS)
    ticket = client.post(
        f"{API}/support/tickets", json={"topic": "question", "message": "acme private question"}
    )
    assert ticket.status_code == 201, ticket.text
    (member,) = client.get(f"{API}/organizations/current/members").json()
    invite = client.post(
        f"{API}/organizations/current/invitations",
        json={"email": "invitee@acme.example", "role": "viewer"},
    )
    assert invite.status_code == 202, invite.text
    (invitation,) = client.get(f"{API}/organizations/current/invitations").json()
    with api.sessions() as db:
        owner_id = db.scalar(select(User.id).where(User.email == "owner@acme.example"))
        mailbox = InboxAccount(
            organization_id=seeder.org_id("acme"),
            provider=InboxProvider.IMAP,
            email_address="sales@acme.example",
            imap_host="imap.acme.example",
            username="sales@acme.example",
            credentials_encrypted=b"encrypted",
            created_by_user_id=owner_id,
        )
        db.add(mailbox)
        db.flush()
        db.add(
            InboxAccountAccess(
                organization_id=mailbox.organization_id, account_id=mailbox.id, user_id=owner_id
            )
        )
        folder = InboxFolder(
            organization_id=mailbox.organization_id,
            account_id=mailbox.id,
            name="INBOX",
            display_name="Inbox",
            role=InboxFolderRole.INBOX,
            uidvalidity=1,
        )
        db.add(folder)
        db.flush()
        message = InboxMessage(
            organization_id=mailbox.organization_id,
            account_id=mailbox.id,
            folder_id=folder.id,
            uid=1,
            subject="acme private mail",
            from_address="ceo@acme.example",
            received_at=datetime.now(UTC),
            size=100,
            attachments=[
                {"part": "2", "filename": "x.pdf", "content_type": "application/pdf", "size": 5}
            ],
        )
        scheduled = InboxScheduledMail(
            organization_id=mailbox.organization_id,
            account_id=mailbox.id,
            user_id=owner_id,
            send_at=datetime.now(UTC) + timedelta(days=1),
            subject="acme private mail",
            body_text="acme private mail",
            details={"recipients": ["ceo@acme.example"], "attachments": 0},
            message_id="<1@acme.example>",
            raw=b"",
        )
        db.add_all([message, scheduled])
        db.commit()
    ids = {
        "domain_id": domain_id,
        "report_id": str(report_id),
        "ticket_id": ticket.json()["id"],
        "member_id": member["id"],
        "invitation_id": invitation["id"],
        "account_id": str(mailbox.id),
        "message_id": str(message.id),
        "scheduled_id": str(scheduled.id),
        "ip": "192.0.2.1",
    }
    return Victim(
        client,
        ids | {"part": "2"},  # an attachment's number: not secret, and in every page
        secrets=[
            *ids.values(),
            "acme.example",
            "acme private question",
            "owner@acme.example",
            "acme private mail",
        ],
    )


@pytest.fixture
def attacker(api: ApiHarness) -> TestClient:
    return api.signup("owner@beta.example", "Beta")


def _tenant_id_routes() -> list[tuple[str, str]]:
    return [
        (method, path)
        for method, path in _routes()
        if PARAM.search(path)
        and not path.startswith(f"{API}/platform/")
        and (method, path) not in NOT_TENANT_IDS
    ]


def test_every_id_route_is_covered(victim: Victim) -> None:
    for method, path in _tenant_id_routes():
        missing = set(PARAM.findall(path)) - victim.ids.keys()
        assert not missing, f"{method} {path}: add a victim object for {missing}"


def test_other_tenant_cannot_reach_objects_by_id(victim: Victim, attacker: TestClient) -> None:
    routes = _tenant_id_routes()
    assert len(routes) >= 14
    for method, path in routes:
        url = PARAM.sub(lambda m: victim.ids[m.group(1)], path)
        resp = attacker.request(method, url, params=PERIOD, json=BODIES.get((method, path)))
        secrets = victim.secrets
        if path == f"{API}/sources/{{ip}}":
            # IPs aren't owned by a tenant: the attacker may ask, but sees only its own
            # (empty) data for the period that holds the victim's report.
            assert resp.status_code == 200 and resp.json()["summary"]["messages"] == 0
            assert victim.client.get(url, params=PERIOD).json()["summary"]["messages"] == 10
            secrets = [s for s in secrets if s != victim.ids["ip"]]  # echoed back as asked
        elif path == f"{API}/ai/explanations/sources/{{ip}}":
            # Only the attacker's own explanation of that IP (none), and without reports of
            # its own there is nothing to explain: the AI is never asked.
            if method == "GET":
                assert resp.status_code == 200 and resp.json() is None
            else:
                assert resp.status_code == 400 and "nothing to explain" in resp.text
        else:
            assert resp.status_code in (403, 404), f"{method} {path}: {resp.status_code}"
        assert not any(s in resp.text for s in secrets), f"{method} {path} leaked"

    # Nothing the attacker tried changed the victim's data.
    assert victim.client.get(f"{API}/domains/{victim.ids['domain_id']}").status_code == 200
    assert victim.client.get(f"{API}/reports/{victim.ids['report_id']}").status_code == 200
    ticket = victim.client.get(f"{API}/support/tickets/{victim.ids['ticket_id']}").json()
    assert "hello" not in str(ticket["messages"])
    (member,) = victim.client.get(f"{API}/organizations/current/members").json()
    assert member["role"] == "owner"
    (invitation,) = victim.client.get(f"{API}/organizations/current/invitations").json()
    assert invitation["id"] == victim.ids["invitation_id"]
    (mailbox,) = victim.client.get(f"{API}/inbox/accounts").json()
    assert mailbox["status"] == "syncing" and mailbox["imap_host"] == "imap.acme.example"
    message = victim.client.get(f"{API}/inbox/messages/{victim.ids['message_id']}").json()
    assert message["seen"] is False  # still readable by its owner, and still unread
    assert message["answered"] is False


def test_other_tenant_cannot_act_on_the_victims_mail(victim: Victim, attacker: TestClient) -> None:
    # Mail actions name their messages in the body, which the checks above don't reach.
    for action, whole in (("read", False), ("delete_forever", False), ("read", True)):
        body = {"ids": [victim.ids["message_id"]], "action": action, "whole_threads": whole}
        resp = attacker.post(f"{API}/inbox/messages/actions", json=body)
        assert resp.status_code == 404, action
    message = victim.client.get(f"{API}/inbox/messages/{victim.ids['message_id']}").json()
    assert message["seen"] is False

    # Mail written in the inbox names its message, or its mailbox, in the body too.
    to = [{"address": "attacker@beta.example"}]
    for draft in (
        {"mode": "reply", "message_id": victim.ids["message_id"]},
        {"mode": "forward", "message_id": victim.ids["message_id"], "forward_parts": ["2"]},
        {"mode": "new", "account_id": victim.ids["account_id"]},
    ):
        payload = json.dumps(draft | {"to": to, "html": "<p>hi</p>"})
        later = {"payload": payload, "send_at": (datetime.now(UTC) + timedelta(days=1)).isoformat()}
        for path in ("send", "scheduled"):
            resp = attacker.post(f"{API}/inbox/{path}", data=later)
            assert resp.status_code == 404, draft["mode"]
            assert not any(s in resp.text for s in victim.secrets), draft["mode"]
    (kept,) = victim.client.get(f"{API}/inbox/scheduled").json()
    assert (kept["id"], kept["status"]) == (victim.ids["scheduled_id"], "waiting")

    # Address suggestions come only from the attacker's own mail.
    suggest = {"q": "ceo"}
    assert victim.client.get(f"{API}/inbox/contacts", params=suggest).json() == [
        {"name": None, "address": "ceo@acme.example"}
    ]
    assert attacker.get(f"{API}/inbox/contacts", params=suggest).json() == []
    assert victim.client.get(f"{API}/inbox/signatures").json() == [
        {"account_id": victim.ids["account_id"], "html": ""}  # the PUT above changed nothing
    ]


def test_other_tenant_lists_never_mention_the_victim(victim: Victim, attacker: TestClient) -> None:
    reads = [
        path
        for method, path in _routes()
        if method == "GET"
        and not PARAM.search(path)
        and not path.startswith(f"{API}/platform/")
        and ("GET", path) not in PUBLIC
        and path not in NOT_TENANT_READS
    ]
    assert len(reads) >= 12
    # Control: the same reads do show the data to its owner.
    owner_view = "".join(victim.client.get(path, params=PERIOD).text for path in reads)
    for secret in ("acme.example", victim.ids["report_id"], victim.ids["ip"]):
        assert secret in owner_view
    for path in reads:
        resp = attacker.get(path, params=PERIOD)
        assert resp.status_code == 200, f"{path}: {resp.status_code} {resp.text[:200]}"
        assert not any(s in resp.text for s in victim.secrets), f"{path} leaked"


def test_other_tenant_cannot_switch_into_or_act_on_the_victim(
    victim: Victim, attacker: TestClient
) -> None:
    switch = attacker.post(f"{API}/organizations/current", json={"slug": "acme"})
    assert switch.status_code in (403, 404)
    assert attacker.get(f"{API}/organizations/current").json()["slug"] == "beta"

    transfer = attacker.post(
        f"{API}/organizations/current/transfer-ownership",
        json={"member_id": victim.ids["member_id"]},
    )
    assert transfer.status_code in (403, 404)
    # A forged X-Organization style header or query parameter is ignored.
    forged = attacker.get(f"{API}/domains", params={"organization_id": "acme"})
    assert forged.json() == []


def test_platform_routes_refuse_normal_users(victim: Victim) -> None:
    routes = [(m, p) for m, p in _routes() if p.startswith(f"{API}/platform/")]
    assert len(routes) >= 20
    for method, path in routes:
        url = PARAM.sub(lambda _: str(uuid.uuid4()), path)
        resp = victim.client.request(method, url, json={})
        assert resp.status_code == 403, f"{method} {path}: {resp.status_code}"


def test_non_public_routes_refuse_anonymous_requests(api: ApiHarness) -> None:
    anonymous = api.client()
    for method, path in _routes():
        if (method, path) in PUBLIC:
            continue
        url = PARAM.sub(lambda _: str(uuid.uuid4()), path)
        resp = anonymous.request(method, url, json={})
        assert resp.status_code in (401, 403), f"{method} {path}: {resp.status_code}"
