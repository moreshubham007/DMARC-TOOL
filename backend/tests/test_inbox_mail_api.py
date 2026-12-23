"""Reading the master inbox through the HTTP API: folders, lists, search, flags, attachments
and who may see a mailbox (real PostgreSQL, fake mail servers)."""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select, update

from app.api.v1.inbox import get_flag_push, get_mail_server_check, get_source_opener
from app.core import crypto
from app.database.models import AuditLog, InboxAccount, InboxFolder, InboxMessage
from app.database.models.enums import InboxAccountStatus, InboxFolderRole
from app.inbox import sync
from app.inbox.imap_client import FetchedMessage, FolderStatus, ImapAuthError
from app.services.inbox_mail_service import DOWNLOAD_LIMIT, search_query
from tests.conftest import ApiHarness
from tests.helpers import make_settings
from tests.test_domains_api import _join
from tests.test_inbox_api import FakeCheck, _connect

pytestmark = pytest.mark.integration

API = "/api/v1/inbox"
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def _pdf_mail() -> bytes:
    msg = EmailMessage()
    msg["From"] = "Client <client@example.com>"
    msg["Subject"] = "Invoice 42"
    msg.set_content("The invoice is attached.")
    msg.add_attachment(b"%PDF-1.7 data", maintype="application", subtype="pdf", filename="Fä.pdf")
    return msg.as_bytes()


class FakeSource:
    """Stands in for the mail server when an attachment is downloaded."""

    def __init__(self, raw: bytes, uidvalidity: int = 7) -> None:
        self.raw, self.uidvalidity = raw, uidvalidity
        self.calls: list[object] = []
        self.closed = False

    def examine(self, name: str) -> FolderStatus:
        self.calls.append(("examine", name))
        return FolderStatus(self.uidvalidity, 100, None)

    def fetch(self, uids: list[int], limit: int = 0) -> list[FetchedMessage]:
        self.calls.append(("fetch", uids, limit))
        return [FetchedMessage(uids[0], frozenset(), None, len(self.raw), self.raw)]

    def close(self) -> None:
        self.closed = True


class Setup:
    def __init__(self, api: ApiHarness, owner: TestClient, mailbox: dict) -> None:  # type: ignore[type-arg]
        self.api, self.owner, self.mailbox = api, owner, mailbox
        self.pushed: list[tuple[uuid.UUID, list[str]]] = []
        self.source = FakeSource(_pdf_mail())
        self.opener: Callable[[InboxAccount], FakeSource] = lambda _: self.source
        api.app.dependency_overrides[get_flag_push] = lambda: (
            lambda message_id, fields: self.pushed.append((message_id, fields))
        )
        api.app.dependency_overrides[get_source_opener] = lambda: lambda a: self.opener(a)
        self.ids = self._seed()

    def _seed(self) -> dict[str, str]:
        with self.api.sessions() as db:
            account = db.get(InboxAccount, uuid.UUID(self.mailbox["id"]))
            assert account is not None
            folders = {
                role: InboxFolder(
                    organization_id=account.organization_id,
                    account_id=account.id,
                    name=name,
                    display_name=name.title(),
                    role=role,
                    uidvalidity=7,
                )
                for name, role in (("INBOX", InboxFolderRole.INBOX), ("Sent", InboxFolderRole.SENT))
            }
            db.add_all(folders.values())
            db.flush()

            def message(
                role: InboxFolderRole, uid: int, subject: str, hours: int, **kw: object
            ) -> InboxMessage:
                fields: dict[str, object] = {
                    "from_name": "Client",
                    "from_address": "client@example.com",
                    "snippet": f"About {subject}",
                    "body_text": f"Body of {subject}",
                } | kw
                row = InboxMessage(
                    organization_id=account.organization_id,
                    account_id=account.id,
                    folder_id=folders[role].id,
                    uid=uid,
                    subject=subject,
                    received_at=NOW - timedelta(hours=hours),
                    size=500,
                    **fields,
                )
                db.add(row)
                return row

            rows = {
                "invoice": message(
                    InboxFolderRole.INBOX,
                    11,
                    "Invoice 42",
                    3,
                    body_html="<p>The invoice</p>",
                    to_addresses=[{"name": "Sales", "address": "sales@acme.example"}],
                    attachments=[
                        {
                            "part": "2",
                            "filename": "Fä.pdf",
                            "content_type": "application/pdf",
                            "size": 13,
                        }
                    ],
                ),
                "meeting": message(
                    InboxFolderRole.INBOX, 12, "Meeting on Monday", 2, seen=True, flagged=True
                ),
                "hello": message(
                    InboxFolderRole.INBOX,
                    13,
                    "Hello again",
                    1,
                    from_name="Ann",
                    from_address="ann@other.example",
                ),
                "reply": message(InboxFolderRole.SENT, 5, "Re: Invoice 42", 0, seen=True),
            }
            db.commit()
            return {
                "inbox": str(folders[InboxFolderRole.INBOX].id),
                "sent": str(folders[InboxFolderRole.SENT].id),
            } | {name: str(row.id) for name, row in rows.items()}

    def subjects(self, client: TestClient | None = None, **params: str | int) -> list[str]:
        resp = (client or self.owner).get(f"{API}/messages", params=params)
        assert resp.status_code == 200, resp.text
        return [m["subject"] for m in resp.json()["items"]]


@pytest.fixture
def setup(api: ApiHarness, monkeypatch: pytest.MonkeyPatch) -> Setup:
    api.app.dependency_overrides[get_mail_server_check] = lambda: FakeCheck()
    settings = make_settings(mailbox_encryption_keys=SecretStr(Fernet.generate_key().decode()))
    monkeypatch.setattr(crypto, "get_settings", lambda: settings)
    owner = api.signup("owner@acme.example", "Acme")
    return Setup(api, owner, _connect(owner))


def test_search_terms_become_safe_prefix_queries() -> None:
    assert search_query("Re: Invoice #42") == "'re':* & 'invoice':* & '42':*"
    assert search_query("client@example.com.") == "'client@example.com':*"
    assert search_query("o'brien\\ & !") == "'o':* & 'brien':*"
    assert search_query("!!! ... @") is None
    assert search_query("a b c d e f g h i j").count(":*") == 8  # type: ignore[union-attr]


def test_folders_lists_search_and_filters(setup: Setup) -> None:
    folders = setup.owner.get(f"{API}/folders").json()
    assert [(f["name"], f["role"], f["unread"]) for f in folders] == [
        ("Inbox", "inbox", 2),
        ("Sent", "sent", 0),
    ]
    assert setup.subjects() == ["Hello again", "Meeting on Monday", "Invoice 42"]  # every Inbox
    first = setup.owner.get(f"{API}/messages").json()["items"][2]
    assert first["mailbox"] == "Sales" and first["has_attachments"] is True
    assert first["seen"] is False and "body_text" not in first

    assert setup.subjects(folder_id=setup.ids["sent"]) == ["Re: Invoice 42"]
    assert setup.subjects(q="inv") == ["Invoice 42"]  # a prefix, within the view
    assert setup.subjects(q="inv", folder_id=setup.ids["sent"]) == ["Re: Invoice 42"]
    assert setup.subjects(q="client@example.com") == ["Meeting on Monday", "Invoice 42"]
    assert setup.subjects(q="ann monday") == []
    assert setup.subjects(q="!!!") == ["Hello again", "Meeting on Monday", "Invoice 42"]
    assert setup.subjects(unread=True) == ["Hello again", "Invoice 42"]
    assert setup.subjects(flagged=True) == ["Meeting on Monday"]

    page = setup.owner.get(f"{API}/messages", params={"page": 2, "page_size": 2}).json()
    assert page["total"] == 3 and [m["subject"] for m in page["items"]] == ["Invoice 42"]
    missing = setup.owner.get(f"{API}/messages", params={"folder_id": str(uuid.uuid4())})
    assert missing.status_code == 404


def test_reading_and_marks_and_the_unread_badge(setup: Setup) -> None:
    url = f"{API}/messages/{setup.ids['invoice']}"
    message = setup.owner.get(url).json()
    assert message["body_html"] == "<p>The invoice</p>" and message["folder"] == "Inbox"
    assert message["to"] == [{"name": "Sales", "address": "sales@acme.example"}]
    assert message["attachments"][0]["filename"] == "Fä.pdf"
    assert setup.owner.get("/api/v1/auth/me").json()["inbox_unread"] == 2

    marked = setup.owner.patch(url, json={"seen": True})
    assert marked.status_code == 200 and marked.json()["seen"] is True
    assert setup.pushed == [(uuid.UUID(setup.ids["invoice"]), ["seen"])]
    setup.owner.patch(url, json={"seen": True, "flagged": True})
    assert setup.pushed[-1] == (uuid.UUID(setup.ids["invoice"]), ["flagged"])  # only changes
    setup.owner.patch(url, json={})
    assert len(setup.pushed) == 2
    assert setup.owner.get("/api/v1/auth/me").json()["inbox_unread"] == 1
    assert setup.owner.get(f"{API}/folders").json()[0]["unread"] == 1


def test_only_members_given_access_see_the_mail(api: ApiHarness, setup: Setup) -> None:
    owner, mailbox_url = setup.owner, f"{API}/accounts/{setup.mailbox['id']}/access"
    analyst = _join(api, owner, "analyst@acme.example", "analyst")
    viewer = _join(api, owner, "viewer@acme.example", "viewer")
    admin = _join(api, owner, "admin@acme.example", "admin")
    message_url = f"{API}/messages/{setup.ids['invoice']}"

    for outsider in (analyst, admin):  # admins manage the mailbox, but read it only if granted
        assert outsider.get(f"{API}/folders").json() == []
        assert setup.subjects(outsider) == []
        assert outsider.get(message_url).status_code == 404
        assert outsider.patch(message_url, json={"seen": True}).status_code == 404
        assert outsider.get(f"{message_url}/attachments/2").status_code == 404
        assert outsider.get("/api/v1/auth/me").json()["inbox_unread"] == 0
    assert analyst.get(mailbox_url).status_code == 404
    assert viewer.get(mailbox_url).status_code == 404

    members = {m["email"]: m for m in admin.get(mailbox_url).json()}
    assert members["owner@acme.example"]["has_access"] is True
    viewer_row = members["viewer@acme.example"]
    assert (viewer_row["role"], viewer_row["has_access"]) == ("viewer", False)
    ids = {email: m["user_id"] for email, m in members.items()}
    granted = admin.put(
        mailbox_url, json={"user_ids": [ids["owner@acme.example"], ids["viewer@acme.example"]]}
    )
    assert granted.status_code == 200, granted.text
    assert {m["email"] for m in granted.json() if m["has_access"]} == {
        "owner@acme.example",
        "viewer@acme.example",
    }

    # A viewer given access reads the mail but can't change it, or who sees it.
    assert setup.subjects(viewer) == ["Hello again", "Meeting on Monday", "Invoice 42"]
    assert viewer.get(message_url).status_code == 200
    assert viewer.patch(message_url, json={"seen": True}).status_code == 403
    assert viewer.get(mailbox_url).status_code == 403
    assert viewer.get("/api/v1/auth/me").json()["inbox_unread"] == 2

    stranger = str(uuid.uuid4())
    assert admin.put(mailbox_url, json={"user_ids": [stranger]}).status_code == 400
    assert admin.put(mailbox_url, json={"user_ids": []}).status_code == 200
    assert owner.get(message_url).status_code == 404  # even its owner, once removed
    with api.sessions() as db:
        audit = db.execute(
            select(AuditLog.action, AuditLog.details)
            .where(AuditLog.action.like("inbox.access_%"))
            .order_by(AuditLog.created_at)
        ).all()
    assert sorted((action, details["member"]) for action, details in audit) == [
        ("inbox.access_granted", "viewer@acme.example"),
        ("inbox.access_revoked", "owner@acme.example"),
        ("inbox.access_revoked", "viewer@acme.example"),
    ]


def test_attachments_are_downloaded_from_the_mail_server(api: ApiHarness, setup: Setup) -> None:
    url = f"{API}/messages/{setup.ids['invoice']}/attachments/2"
    resp = setup.owner.get(url)
    assert resp.status_code == 200, resp.text
    assert resp.content == b"%PDF-1.7 data"
    assert resp.headers["content-type"] == "application/octet-stream"
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["content-disposition"] == (
        "attachment; filename=\"F_.pdf\"; filename*=UTF-8''F%C3%A4.pdf"
    )
    assert setup.source.calls == [("examine", "INBOX"), ("fetch", [11], DOWNLOAD_LIMIT)]
    assert setup.source.closed

    assert (
        setup.owner.get(f"{API}/messages/{setup.ids['invoice']}/attachments/3").status_code == 404
    )
    assert (
        setup.owner.get(f"{API}/messages/{setup.ids['invoice']}/attachments/x").status_code == 422
    )

    setup.source.uidvalidity = 8  # the server renumbered the folder
    assert setup.owner.get(url).status_code == 409

    def refuse(_: InboxAccount) -> FakeSource:
        raise ImapAuthError("refused")

    setup.opener = refuse
    refused = setup.owner.get(url)
    assert refused.status_code == 400 and "Reconnect the mailbox" in refused.json()["detail"]

    with api.sessions() as db:
        db.execute(update(InboxMessage).values(size=DOWNLOAD_LIMIT + 1))
        db.commit()
    too_large = setup.owner.get(url)
    assert too_large.status_code == 400 and "too large" in too_large.json()["detail"]


class FakeFlagServer:
    def __init__(self, uidvalidity: int = 7) -> None:
        self.uidvalidity = uidvalidity
        self.stored: list[tuple[str, int, str, bool]] = []
        self.folder = ""

    def select(self, name: str) -> FolderStatus:
        self.folder = name
        return FolderStatus(self.uidvalidity, 100, None)

    def store(self, uid: int, flag: str, on: bool) -> None:
        self.stored.append((self.folder, uid, flag, on))

    def close(self) -> None:
        pass


def test_marks_are_copied_to_the_mail_server(api: ApiHarness, setup: Setup) -> None:
    server = FakeFlagServer()
    message_id = uuid.UUID(setup.ids["meeting"])
    sync.push_flags(api.sessions, message_id, ["seen", "flagged"], lambda _: server)
    assert server.stored == [("INBOX", 12, "\\Seen", True), ("INBOX", 12, "\\Flagged", True)]

    setup.owner.patch(f"{API}/messages/{message_id}", json={"flagged": False})
    server.stored.clear()
    sync.push_flags(api.sessions, message_id, ["flagged"], lambda _: server)
    assert server.stored == [("INBOX", 12, "\\Flagged", False)]  # the value it has now

    renumbered = FakeFlagServer(uidvalidity=8)  # the UID may now name another message
    sync.push_flags(api.sessions, message_id, ["seen"], lambda _: renumbered)
    assert renumbered.stored == []

    server.stored.clear()
    with api.sessions() as db:
        db.execute(update(InboxAccount).values(status=InboxAccountStatus.PAUSED))
        db.commit()
    sync.push_flags(api.sessions, message_id, ["seen"], lambda _: server)
    sync.push_flags(api.sessions, uuid.uuid4(), ["seen"], lambda _: server)  # deleted since
    assert server.stored == []
