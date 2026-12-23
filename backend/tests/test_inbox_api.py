"""Master inbox mailbox endpoints through the HTTP API (real PostgreSQL, fake mail servers)."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select, update

from app.api.v1.inbox import get_mail_server_check
from app.core import crypto
from app.database.models import (
    AuditLog,
    InboxAccount,
    InboxAccountAccess,
    Organization,
    User,
)
from app.database.models.enums import InboxAccountStatus
from app.services.errors import ValidationError
from app.services.inbox_service import MailServer
from tests.conftest import ApiHarness
from tests.helpers import make_settings
from tests.test_domains_api import _join

pytestmark = pytest.mark.integration

API = "/api/v1/inbox"
BODY = {
    "email_address": "Sales@Acme.example",
    "display_name": "Sales",
    "imap_host": "IMAP.Example.com",
    "smtp_host": "smtp.example.com",
    "smtp_port": 587,
    "password": "app-password-123",
}


class FakeCheck:
    """Stands in for signing in to the mail servers."""

    def __init__(self) -> None:
        self.calls: list[tuple[MailServer, str]] = []
        self.error: str | None = None

    def __call__(self, server: MailServer, password: str) -> MailServer:
        self.calls.append((server, password))
        if self.error:
            raise ValidationError(self.error)
        return replace(server, imap_host=server.imap_host.lower())


@pytest.fixture
def check(api: ApiHarness, monkeypatch: pytest.MonkeyPatch) -> FakeCheck:
    fake = FakeCheck()
    api.app.dependency_overrides[get_mail_server_check] = lambda: fake
    settings = make_settings(mailbox_encryption_keys=SecretStr(Fernet.generate_key().decode()))
    monkeypatch.setattr(crypto, "get_settings", lambda: settings)
    return fake


@pytest.fixture
def owner(api: ApiHarness) -> TestClient:
    return api.signup("owner@acme.example", "Acme")


def _connect(client: TestClient, **changes: object) -> dict:  # type: ignore[type-arg]
    resp = client.post(f"{API}/accounts", json=BODY | changes)
    assert resp.status_code == 201, resp.text
    return resp.json()  # type: ignore[no-any-return]


def test_connecting_signs_in_and_never_returns_the_password(
    api: ApiHarness, owner: TestClient, check: FakeCheck
) -> None:
    mailbox = _connect(owner)

    assert mailbox["email_address"] == "sales@acme.example"
    assert mailbox["imap_host"] == "imap.example.com"
    assert mailbox["smtp_host"] == "smtp.example.com" and mailbox["smtp_port"] == 587
    assert mailbox["username"] == "Sales@Acme.example"  # as typed: some servers care
    assert mailbox["status"] == "syncing"
    assert mailbox["connected_by"] == "owner@acme.example"
    assert mailbox["has_access"] is True and mailbox["can_manage"] is True
    ((server, password),) = check.calls
    assert password == "app-password-123" and server.imap_port == 993

    listed = owner.get(f"{API}/accounts")
    assert [m["id"] for m in listed.json()] == [mailbox["id"]]
    assert "app-password-123" not in listed.text
    with api.sessions() as db:
        account = db.scalars(select(InboxAccount)).one()
        assert b"app-password-123" not in account.credentials_encrypted
        assert crypto.decrypt(account.credentials_encrypted) == "app-password-123"
        assert db.scalar(
            select(AuditLog.details).where(AuditLog.action == "inbox.account_connected")
        ) == {"email_address": "sales@acme.example"}


def test_a_mailbox_can_start_copying_from_a_date_or_from_now(
    owner: TestClient, check: FakeCheck
) -> None:
    start = datetime(2026, 12, 1, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    dated = _connect(owner, sync_from=start.isoformat())
    assert datetime.fromisoformat(dated["sync_from"]) == start
    # "From now on" comes with the browser's clock, which may run fast: never later than now.
    fast = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    now_on = _connect(owner, email_address="support@acme.example", sync_from=fast)
    assert datetime.fromisoformat(now_on["sync_from"]) <= datetime.now(UTC)
    assert _connect(owner, email_address="info@acme.example")["sync_from"] is None
    naive = BODY | {"email_address": "jobs@acme.example", "sync_from": "2026-12-01T00:00:00"}
    assert owner.post(f"{API}/accounts", json=naive).status_code == 422  # whose midnight?


def test_connecting_refuses_duplicates_failed_sign_ins_and_viewers(
    api: ApiHarness, owner: TestClient, check: FakeCheck
) -> None:
    _connect(owner)
    duplicate = owner.post(f"{API}/accounts", json=BODY | {"email_address": "sales@acme.example"})
    assert duplicate.status_code == 409

    check.error = "imap.example.com refused the sign-in (Invalid credentials)."
    refused = owner.post(f"{API}/accounts", json=BODY | {"email_address": "ops@acme.example"})
    assert refused.status_code == 400
    assert refused.json()["detail"] == check.error

    viewer = _join(api, owner, "viewer@acme.example", "viewer")
    denied = viewer.post(f"{API}/accounts", json=BODY | {"email_address": "v@acme.example"})
    assert denied.status_code == 403
    with api.sessions() as db:
        assert db.scalars(select(InboxAccount.email_address)).all() == ["sales@acme.example"]


def test_the_free_tier_allows_one_mailbox(
    api: ApiHarness, owner: TestClient, check: FakeCheck
) -> None:
    with api.sessions() as db:
        db.execute(update(Organization).values(trial_ends_at=datetime.now(UTC) - timedelta(days=1)))
        db.commit()
    _connect(owner)
    second = owner.post(f"{API}/accounts", json=BODY | {"email_address": "ops@acme.example"})
    assert second.status_code == 409
    assert "Your plan allows 1 mailbox" in second.json()["detail"]


def test_members_see_only_the_mailboxes_they_may_use(
    api: ApiHarness, owner: TestClient, check: FakeCheck
) -> None:
    mailbox = _connect(owner)
    url = f"{API}/accounts/{mailbox['id']}"
    analyst = _join(api, owner, "analyst@acme.example", "analyst")
    admin = _join(api, owner, "admin@acme.example", "admin")

    assert analyst.get(f"{API}/accounts").json() == []
    assert analyst.patch(url, json={"paused": True}).status_code == 404
    assert (
        analyst.post(
            f"{url}/reconnect", json={"imap_host": "x.example", "password": "p"}
        ).status_code
        == 404
    )
    assert analyst.delete(url).status_code == 404

    (seen_by_admin,) = admin.get(f"{API}/accounts").json()  # admins manage every mailbox
    assert seen_by_admin["has_access"] is False and seen_by_admin["can_manage"] is True

    own = _connect(analyst, email_address="analyst-box@acme.example")
    assert [m["id"] for m in analyst.get(f"{API}/accounts").json()] == [own["id"]]
    assert own["can_manage"] is True
    assert {m["id"] for m in owner.get(f"{API}/accounts").json()} == {mailbox["id"], own["id"]}

    # Given access to the owner's mailbox, the analyst can read it but not change it.
    with api.sessions() as db:
        analyst_id = db.scalar(select(User.id).where(User.email == "analyst@acme.example"))
        org_id = db.scalar(select(Organization.id).where(Organization.slug == "acme"))
        db.add(
            InboxAccountAccess(organization_id=org_id, account_id=mailbox["id"], user_id=analyst_id)
        )
        db.commit()
    granted = {m["id"]: m for m in analyst.get(f"{API}/accounts").json()}[mailbox["id"]]
    assert granted["has_access"] is True and granted["can_manage"] is False
    assert analyst.patch(url, json={"paused": True}).status_code == 403
    assert analyst.delete(url).status_code == 403


def test_pause_rename_reconnect_and_remove(
    api: ApiHarness, owner: TestClient, check: FakeCheck
) -> None:
    mailbox = _connect(owner)
    url = f"{API}/accounts/{mailbox['id']}"

    assert owner.patch(url, json={"paused": True}).json()["status"] == "paused"
    assert owner.patch(url, json={"paused": False}).json()["status"] == "syncing"
    assert owner.patch(url, json={"display_name": " Team "}).json()["display_name"] == "Team"
    assert owner.patch(url, json={}).json()["display_name"] == "Team"  # unchanged
    assert owner.patch(url, json={"display_name": None}).json()["display_name"] is None

    with api.sessions() as db:
        db.execute(
            update(InboxAccount).values(
                status=InboxAccountStatus.AUTH_FAILED, last_error="refused the sign-in"
            )
        )
        db.commit()
    reconnected = owner.post(
        f"{url}/reconnect",
        json={"imap_host": "imap.example.com", "smtp_host": "", "password": "new-password"},
    )
    assert reconnected.status_code == 200, reconnected.text
    body = reconnected.json()
    assert body["status"] == "syncing" and body["last_error"] is None
    assert body["smtp_host"] is None and body["smtp_port"] is None  # replies turned off
    assert body["username"] == "sales@acme.example"
    with api.sessions() as db:
        account = db.scalars(select(InboxAccount)).one()
        assert crypto.decrypt(account.credentials_encrypted) == "new-password"

    assert owner.delete(url).status_code == 204
    assert owner.get(f"{API}/accounts").json() == []
    with api.sessions() as db:
        assert db.scalars(select(InboxAccount)).all() == []
        actions = set(db.scalars(select(AuditLog.action).where(AuditLog.action.like("inbox.%"))))
        assert actions == {
            "inbox.account_connected",
            "inbox.account_reconnected",
            "inbox.account_removed",
        }
