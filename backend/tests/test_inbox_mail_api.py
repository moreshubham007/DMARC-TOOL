"""Reading the master inbox through the HTTP API: folders, lists, search, flags, attachments
and who may see a mailbox (real PostgreSQL, fake mail servers)."""

import email
import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email import policy
from email.message import EmailMessage
from types import SimpleNamespace
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select, update

from app.api.v1.inbox import (
    get_flag_push,
    get_mail_opener,
    get_mail_sender,
    get_mail_server_check,
    get_scheduled_queue,
    get_sent_filer,
    get_source_opener,
    get_sync_queue,
)
from app.core import crypto, rate_limit
from app.database.models import (
    AuditLog,
    InboxAccount,
    InboxFolder,
    InboxMessage,
    InboxScheduledMail,
    User,
)
from app.database.models.enums import (
    AiLabel,
    AiStatus,
    InboxAccountStatus,
    InboxFolderRole,
    InboxProvider,
    ScheduledStatus,
)
from app.inbox import sync
from app.inbox.imap_client import FetchedMessage, FolderStatus, ImapAuthError, ImapError, Moved
from app.inbox.reply import Mail
from app.inbox.smtp import SmtpAuthError, SmtpError, SmtpRefusedError, SmtpUnsureError
from app.services import inbox_mail_service
from app.services.errors import ValidationError
from app.services.inbox_mail_service import DOWNLOAD_LIMIT, Filing, search_query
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


class FakeMailServer:
    """Stands in for a mailbox's server in mail actions. Moved mail gets UIDs from 100 on."""

    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.uidvalidity = 7  # every folder's, as seeded
        self.copyuid: int | None = 7  # the UIDVALIDITY a move reports; None: it reports none
        self.all_mail: str | None = None
        self.broken = ""  # a folder that can't be opened
        self.folder = ""
        self.next_uid = 100
        self.closed = 0

    def select(self, name: str) -> FolderStatus:
        if name == self.broken:
            raise ImapError("Lost the connection to imap.example.com: timed out")
        self.folder = name
        return FolderStatus(self.uidvalidity, 1000, None)

    def move(self, uids: list[int], name: str) -> Moved | None:
        self.calls.append(("move", self.folder, uids, name))
        new = dict(zip(uids, range(self.next_uid, self.next_uid + len(uids)), strict=True))
        self.next_uid += len(uids)
        return None if self.copyuid is None else Moved(self.copyuid, new)

    def delete_forever(self, uids: list[int]) -> None:
        self.calls.append(("delete_forever", self.folder, uids))

    def all_mail_folder(self) -> str | None:
        return self.all_mail

    def close(self) -> None:
        self.closed += 1


class Setup:
    def __init__(self, api: ApiHarness, owner: TestClient, mailbox: dict) -> None:  # type: ignore[type-arg]
        self.api, self.owner, self.mailbox = api, owner, mailbox
        self.pushed: list[tuple[list[uuid.UUID], list[str]]] = []
        self.source = FakeSource(_pdf_mail())
        self.opener: Callable[[InboxAccount], FakeSource] = lambda _: self.source
        api.app.dependency_overrides[get_flag_push] = lambda: (
            lambda message_ids, fields: self.pushed.append((message_ids, fields))
        )
        api.app.dependency_overrides[get_source_opener] = lambda: lambda a: self.opener(a)
        self.server = FakeMailServer()
        self.mail_opener: Callable[[InboxAccount], FakeMailServer] = lambda _: self.server
        api.app.dependency_overrides[get_mail_opener] = lambda: lambda a: self.mail_opener(a)
        self.sent: list[tuple[str, list[str], bytes]] = []
        self.send_result: list[str] | Exception = []  # refused recipients, or what to raise
        self.filed: list[Filing] = []
        api.app.dependency_overrides[get_mail_sender] = lambda: self._send
        api.app.dependency_overrides[get_sent_filer] = lambda: self.filed.append
        self.queued: list[uuid.UUID] = []
        api.app.dependency_overrides[get_scheduled_queue] = lambda: self.queued.append
        self.ids = self._seed()

    def _send(self, account: InboxAccount, mail: Mail) -> list[str]:
        if isinstance(self.send_result, Exception):
            raise self.send_result
        self.sent.append((account.email_address, mail.recipients, mail.raw))
        return self.send_result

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
    assert [(f["name"], f["role"], f["unread"], f["total"]) for f in folders] == [
        ("Inbox", "inbox", 2, 3),
        ("Sent", "sent", 0, 1),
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

    top = setup.owner.get(f"{API}/messages", params={"page_size": 2}).json()
    assert [m["subject"] for m in top["items"]] == ["Hello again", "Meeting on Monday"]
    assert top["total"] == 3 and top["next_cursor"]
    rest = setup.owner.get(
        f"{API}/messages", params={"page_size": 2, "cursor": top["next_cursor"]}
    ).json()
    assert [m["subject"] for m in rest["items"]] == ["Invoice 42"] and rest["next_cursor"] is None
    missing = setup.owner.get(f"{API}/messages", params={"folder_id": str(uuid.uuid4())})
    assert missing.status_code == 404


def test_search_covers_recipients_and_file_names(setup: Setup) -> None:
    with setup.api.sessions() as db:
        meeting = db.get(InboxMessage, uuid.UUID(setup.ids["meeting"]))
        assert meeting is not None
        meeting.cc_addresses = [{"name": "Priya Shah", "address": "priya@partner.example"}]
        meeting.attachments = [
            {"part": "2", "filename": "Q3-Budget_final.pdf", "content_type": "x/y", "size": 1},
            {"part": "3", "filename": None, "content_type": "x/y", "size": 1},
        ]
        db.commit()
    assert setup.subjects(q="sales@acme.example") == ["Invoice 42"]  # To
    assert setup.subjects(q="fä.pdf") == ["Invoice 42"]
    for q in ("priya", "priya@partner.example", "budget", "final", "q3-budget_final.pdf"):
        assert setup.subjects(q=q) == ["Meeting on Monday"], q
    assert setup.subjects(q="null") == []  # a file without a name


def test_a_search_without_results_allows_for_typos(setup: Setup) -> None:
    assert setup.subjects(q="invioce") == ["Invoice 42"]
    assert setup.subjects(q="meetting client") == ["Meeting on Monday"]
    assert setup.subjects(q="invioce", folder_id=setup.ids["sent"]) == ["Re: Invoice 42"]
    assert setup.subjects(q="invioce", sort="relevance") == ["Invoice 42"]
    assert setup.subjects(q="invioce 43") == []  # numbers must match
    assert setup.subjects(q="zebra") == []
    other = setup.api.signup("owner@other.example", "Other")
    assert setup.subjects(other, q="invioce", scope="all") == []


def test_a_search_sorts_by_relevance(setup: Setup) -> None:
    with setup.api.sessions() as db:
        db.execute(
            update(InboxMessage)
            .where(InboxMessage.id == uuid.UUID(setup.ids["hello"]))
            .values(body_text="The invoice is late")
        )
        db.commit()
    assert setup.subjects(q="invoice") == ["Hello again", "Invoice 42"]  # by date
    best = {"q": "invoice", "sort": "relevance"}
    assert setup.subjects(**best) == ["Invoice 42", "Hello again"]  # the subject counts most
    assert setup.subjects(**best, page_size=1, cursor="1") == ["Hello again"]
    assert setup.subjects(**best, conversations="true") == ["Invoice 42", "Hello again"]
    # Without a search: by date
    assert setup.subjects(sort="relevance") == setup.subjects()


def test_the_list_sorts_widens_to_every_folder_and_continues_after_the_last_row(
    setup: Setup,
) -> None:
    with setup.api.sessions() as db:
        for name, size in (("invoice", 9000), ("meeting", 100), ("hello", 500)):
            db.execute(
                update(InboxMessage)
                .where(InboxMessage.id == uuid.UUID(setup.ids[name]))
                .values(size=size)
            )
        db.commit()
    assert setup.subjects(order="asc") == ["Invoice 42", "Meeting on Monday", "Hello again"]
    # By sender ("Client" twice, then "Ann"), newest first among equals.
    assert setup.subjects(sort="from") == ["Meeting on Monday", "Invoice 42", "Hello again"]
    assert setup.subjects(sort="subject", order="asc") == [
        "Hello again",
        "Invoice 42",
        "Meeting on Monday",
    ]
    assert setup.subjects(sort="size") == ["Invoice 42", "Hello again", "Meeting on Monday"]
    assert setup.subjects(scope="all") == [
        "Re: Invoice 42",
        "Hello again",
        "Meeting on Monday",
        "Invoice 42",
    ]
    assert setup.subjects(scope="all", q="invoice") == ["Re: Invoice 42", "Invoice 42"]
    assert setup.subjects(scope="all", flagged=True) == ["Meeting on Monday"]
    assert setup.subjects(has_attachments=True) == ["Invoice 42"]
    invoice = setup.owner.get(f"{API}/messages", params={"has_attachments": True}).json()
    assert invoice["items"][0]["to_preview"] == [{"name": "Sales", "address": "sales@acme.example"}]
    assert invoice["items"][0]["to_count"] == 1 and invoice["items"][0]["size"] == 9000

    # Sorted by subject, the next items continue from an offset.
    top = setup.owner.get(f"{API}/messages", params={"sort": "subject", "page_size": 2}).json()
    assert top["next_cursor"] == "2"
    assert setup.subjects(sort="subject", page_size=2, cursor="2") == ["Hello again"]

    # By date, from the last row shown: new mail and a message moved away don't shift it.
    top = setup.owner.get(f"{API}/messages", params={"page_size": 1}).json()
    assert [m["subject"] for m in top["items"]] == ["Hello again"]
    with setup.api.sessions() as db:
        hello = db.get(InboxMessage, uuid.UUID(setup.ids["hello"]))
        assert hello is not None
        db.add(
            InboxMessage(
                organization_id=hello.organization_id,
                account_id=hello.account_id,
                folder_id=hello.folder_id,
                uid=99,
                subject="Brand new",
                received_at=NOW,
                size=10,
            )
        )
        db.delete(hello)
        db.commit()
    page = setup.owner.get(f"{API}/messages", params={"page_size": 1, "cursor": top["next_cursor"]})
    assert [m["subject"] for m in page.json()["items"]] == ["Meeting on Monday"]
    assert setup.owner.get(f"{API}/messages", params={"cursor": "x|y"}).status_code == 400
    assert setup.owner.get(f"{API}/messages", params={"sort": "colour"}).status_code == 422


def test_conversations_show_as_their_newest_message_and_open_whole(
    api: ApiHarness, setup: Setup
) -> None:
    # The invoice, the client's follow-up and our reply, in Sent, are one conversation.
    key = "<invoice@client.example>"
    with api.sessions() as db:
        invoice = db.get(InboxMessage, uuid.UUID(setup.ids["invoice"]))
        assert invoice is not None
        followup = InboxMessage(
            organization_id=invoice.organization_id,
            account_id=invoice.account_id,
            folder_id=invoice.folder_id,
            uid=14,
            subject="Re: Invoice 42",
            from_name="Client",
            from_address="client@example.com",
            received_at=NOW - timedelta(minutes=30),
            seen=True,
            size=300,
            thread_key=key,
        )
        db.add(followup)
        invoice.thread_key = key
        db.execute(
            update(InboxMessage)
            .where(InboxMessage.id == uuid.UUID(setup.ids["reply"]))
            .values(thread_key=key, from_name="Sales", from_address="sales@acme.example")
        )
        db.commit()
        setup.ids["followup"] = str(followup.id)

    def rows(**params: str | int) -> list[tuple[Any, ...]]:
        page = setup.owner.get(f"{API}/messages", params={"conversations": True} | params)
        assert page.status_code == 200, page.text
        return [
            (m["subject"], m["seen"], m["thread_count"], [p["name"] for p in m["participants"]])
            for m in page.json()["items"]
        ]

    hello, meeting = ("Hello again", False, 1, ["Ann"]), ("Meeting on Monday", True, 1, ["Client"])
    assert rows() == [
        ("Re: Invoice 42", False, 3, ["Client", "Sales"]),  # unread: the invoice is
        hello,
        meeting,
    ]
    assert rows(page_size=1)[0][0] == "Re: Invoice 42"
    top = setup.owner.get(f"{API}/messages", params={"conversations": True, "page_size": 1})
    assert top.json()["total"] == 4  # the folder's messages, as Outlook counts them
    assert rows(page_size=1, cursor=top.json()["next_cursor"]) == [hello]
    assert rows(unread=True) == [
        hello,
        ("Invoice 42", False, 3, ["Client", "Sales"]),  # the newest unread stands for it
    ]
    assert rows(folder_id=setup.ids["sent"]) == [("Re: Invoice 42", True, 3, ["Client", "Sales"])]
    assert setup.subjects() == ["Re: Invoice 42", "Hello again", "Meeting on Monday", "Invoice 42"]

    # Opened, it shows every message from every folder of the mailbox, newest first.
    thread = setup.owner.get(f"{API}/messages/{setup.ids['followup']}/thread")
    assert [(m["subject"], m["folder_id"]) for m in thread.json()] == [
        ("Re: Invoice 42", setup.ids["sent"]),
        ("Re: Invoice 42", setup.ids["inbox"]),
        ("Invoice 42", setup.ids["inbox"]),
    ]
    alone = setup.owner.get(f"{API}/messages/{setup.ids['meeting']}/thread").json()
    assert [m["subject"] for m in alone] == ["Meeting on Monday"]  # no Message-ID to go by
    assert setup.owner.get(f"{API}/messages/{uuid.uuid4()}/thread").status_code == 404

    # Its row's actions take the conversation in that folder; our reply stays in Sent.
    assert _act(setup, "read", ["followup"], whole_threads=True).json() == {"changed": 1}
    assert setup.pushed == [([uuid.UUID(setup.ids["invoice"])], ["seen"])]
    _add_folders(api, setup, ("Trash", InboxFolderRole.TRASH))
    assert _act(setup, "delete", ["followup"], whole_threads=True).json() == {"changed": 2}
    assert setup.server.calls == [("move", "INBOX", [11, 14], "Trash")]
    assert rows() == [hello, meeting]
    assert _place(api, setup.ids["reply"]) == ("Sent", 5)


def test_sync_now_starts_the_members_mailboxes_once_each(
    api: ApiHarness, setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    # One rate-limit window for the whole test, even if the minute turns over during it.
    monkeypatch.setattr(rate_limit, "time", SimpleNamespace(time=lambda: 1_800_000_000.0))
    queued: list[uuid.UUID] = []
    api.app.dependency_overrides[get_sync_queue] = lambda: queued.extend
    analyst = _join(api, setup.owner, "analyst@acme.example", "analyst")

    assert setup.owner.post(f"{API}/accounts/sync").json() == {"queued": 1}
    assert queued == [uuid.UUID(setup.mailbox["id"])]
    with api.sessions() as db:
        account = db.get(InboxAccount, uuid.UUID(setup.mailbox["id"]))
        assert account is not None and account.sync_lease_until is not None
    # Still syncing: not started twice. A member without access starts nothing.
    assert setup.owner.post(f"{API}/accounts/sync").json() == {"queued": 0}
    assert analyst.post(f"{API}/accounts/sync").json() == {"queued": 0}
    assert queued == [uuid.UUID(setup.mailbox["id"])]
    for _ in range(4):
        assert setup.owner.post(f"{API}/accounts/sync").status_code == 200
    assert setup.owner.post(f"{API}/accounts/sync").status_code == 429  # 6 a minute


def test_ai_labels_show_in_the_list_and_filter_it_and_the_summary_when_read(
    setup: Setup,
) -> None:
    with setup.api.sessions() as db:
        db.execute(
            update(InboxMessage)
            .where(InboxMessage.id == uuid.UUID(setup.ids["meeting"]))
            .values(
                ai_status=AiStatus.DONE,
                ai_label=AiLabel.MEETING_REQUEST,
                ai_summary="Wants to meet on Monday.",
            )
        )
        db.commit()
    items = setup.owner.get(f"{API}/messages").json()["items"]
    assert {m["subject"]: m["ai_label"] for m in items} == {
        "Hello again": None,
        "Meeting on Monday": "meeting_request",
        "Invoice 42": None,
    }
    assert "ai_summary" not in items[0]  # only when the message is read
    assert setup.subjects(label="meeting_request") == ["Meeting on Monday"]
    assert setup.subjects(label="question") == []
    assert setup.owner.get(f"{API}/messages", params={"label": "spam"}).status_code == 422

    meeting = setup.owner.get(f"{API}/messages/{setup.ids['meeting']}").json()
    assert meeting["ai_summary"] == "Wants to meet on Monday." and meeting["ai_status"] == "done"
    hello = setup.owner.get(f"{API}/messages/{setup.ids['hello']}").json()
    assert hello["ai_summary"] is None and hello["ai_status"] is None


def test_reading_and_marks_and_the_unread_badge(setup: Setup) -> None:
    url = f"{API}/messages/{setup.ids['invoice']}"
    message = setup.owner.get(url).json()
    assert message["body_html"] == "<p>The invoice</p>" and message["folder"] == "Inbox"
    assert message["to"] == [{"name": "Sales", "address": "sales@acme.example"}]
    assert message["attachments"][0]["filename"] == "Fä.pdf"
    assert setup.owner.get("/api/v1/auth/me").json()["inbox_unread"] == 2

    marked = setup.owner.patch(url, json={"seen": True})
    assert marked.status_code == 200 and marked.json()["seen"] is True
    assert setup.pushed == [([uuid.UUID(setup.ids["invoice"])], ["seen"])]
    setup.owner.patch(url, json={"seen": True, "flagged": True})
    assert setup.pushed[-1] == ([uuid.UUID(setup.ids["invoice"])], ["flagged"])  # only changes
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
    for action in ("read", "delete"):
        body = {"ids": [setup.ids["invoice"]], "action": action}
        assert viewer.post(f"{API}/messages/actions", json=body).status_code == 403
    assert setup.server.calls == []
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
        self.stored: list[tuple[str, list[int], str, bool]] = []
        self.folder = ""
        self.signed_in = 0

    def select(self, name: str) -> FolderStatus:
        self.folder = name
        return FolderStatus(self.uidvalidity, 100, None)

    def store(self, uids: list[int], flag: str, on: bool) -> None:
        self.stored.append((self.folder, sorted(uids), flag, on))

    def close(self) -> None:
        pass


def test_marks_are_copied_to_the_mail_server(api: ApiHarness, setup: Setup) -> None:
    server = FakeFlagServer()

    def sign_in(_: InboxAccount) -> FakeFlagServer:
        server.signed_in += 1
        return server

    message_id = uuid.UUID(setup.ids["meeting"])
    sync.push_flags(api.sessions, [message_id], ["seen", "flagged"], sign_in)
    assert server.stored == [
        ("INBOX", [12], "\\Seen", True),
        ("INBOX", [12], "\\Flagged", True),
    ]

    setup.owner.patch(f"{API}/messages/{message_id}", json={"flagged": False})
    server.stored.clear()
    sync.push_flags(api.sessions, [message_id], ["flagged"], sign_in)
    assert server.stored == [("INBOX", [12], "\\Flagged", False)]  # the value it has now

    # Many messages: one sign-in, one change per folder and value.
    server.stored.clear()
    many = [uuid.UUID(setup.ids[name]) for name in ("invoice", "meeting", "hello", "reply")]
    sync.push_flags(api.sessions, many, ["seen"], sign_in)
    assert sorted(server.stored) == [
        ("INBOX", [11, 13], "\\Seen", False),
        ("INBOX", [12], "\\Seen", True),
        ("Sent", [5], "\\Seen", True),
    ]
    assert server.signed_in == 3

    renumbered = FakeFlagServer(uidvalidity=8)  # the UID may now name another message
    sync.push_flags(api.sessions, [message_id], ["seen"], lambda _: renumbered)
    assert renumbered.stored == []

    server.stored.clear()
    with api.sessions() as db:
        db.execute(update(InboxAccount).values(status=InboxAccountStatus.PAUSED))
        db.commit()
    sync.push_flags(api.sessions, [message_id], ["seen"], sign_in)
    sync.push_flags(api.sessions, [uuid.uuid4()], ["seen"], sign_in)  # deleted since
    assert server.stored == []


def _send(client: TestClient, files: list[Any] | None = None, **payload: Any) -> Any:
    """POST /send as the composer does: the draft as JSON in a form field, and files."""
    return client.post(f"{API}/send", data={"payload": json.dumps(payload)}, files=files)


def _schedule(client: TestClient, files: list[Any] | None = None, **payload: Any) -> Any:
    """POST /scheduled for tomorrow, or `send_at`."""
    send_at = payload.pop("send_at", datetime.now(UTC) + timedelta(days=1)).isoformat()
    data = {"payload": json.dumps(payload), "send_at": send_at}
    return client.post(f"{API}/scheduled", data=data, files=files)


def _run_due(api: ApiHarness, setup: Setup, later: timedelta = timedelta()) -> int:
    """What beat and the worker do each minute, `later` from now."""
    with api.sessions() as db:  # time passes
        db.execute(
            update(InboxScheduledMail).values(
                send_at=InboxScheduledMail.send_at - later,
                claimed_at=InboxScheduledMail.claimed_at - later,
            )
        )
        due = inbox_mail_service.due_scheduled(db)
        db.commit()
    for scheduled_id in due * 2:  # a task may be delivered twice
        inbox_mail_service.send_scheduled(
            api.sessions,
            scheduled_id,
            send=setup._send,
            file=setup.filed.append,
            limiter=api.limiter,
        )
    return len(due)


def _parse(raw: bytes) -> EmailMessage:
    msg = email.message_from_bytes(raw, policy=policy.default)
    assert isinstance(msg, EmailMessage)
    return msg


def _audits(api: ApiHarness) -> list[dict[str, Any]]:
    with api.sessions() as db:
        return list(
            db.scalars(
                select(AuditLog.details)
                .where(AuditLog.action == "inbox.mail_sent")
                .order_by(AuditLog.created_at)
            )
        )


def test_replies_go_out_from_the_mailbox_and_mark_the_message_answered(
    api: ApiHarness, setup: Setup
) -> None:
    hello = uuid.UUID(setup.ids["hello"])
    with api.sessions() as db:
        db.execute(
            update(InboxMessage)
            .where(InboxMessage.id == hello)
            .values(
                message_id="<hello@other.example>",
                to_addresses=[
                    {"name": "Sales", "address": "sales@acme.example"},
                    {"name": "Ben", "address": "ben@other.example"},
                ],
                cc_addresses=[{"name": None, "address": "carol@other.example"}],
            )
        )
        # How this mailbox signs its mail: from its newest message in Sent.
        db.execute(
            update(InboxMessage)
            .where(InboxMessage.id == uuid.UUID(setup.ids["reply"]))
            .values(from_name="Sales Team", from_address="Sales@acme.example")
        )
        db.commit()
    url = f"{API}/messages/{hello}"
    ann = {"name": "Ann", "address": "ann@other.example"}
    message = setup.owner.get(url).json()
    assert message["reply_recipients"] == {"to": [ann], "cc": []}
    reply_all = {
        "to": [ann, {"name": "Ben", "address": "ben@other.example"}],
        "cc": [{"name": None, "address": "carol@other.example"}],
    }
    assert message["reply_all_recipients"] == reply_all

    draft = {"mode": "reply", "message_id": str(hello), "subject": "Re: Hello again"}
    resp = _send(setup.owner, **draft, **reply_all, html="<p>See you <b>then</b>.</p>")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"refused": []}
    ((sender, recipients, raw),) = setup.sent
    assert sender == "sales@acme.example"
    assert recipients == ["ann@other.example", "ben@other.example", "carol@other.example"]
    sent = _parse(raw)
    assert sent["From"] == "Sales Team <sales@acme.example>"
    assert (sent["Subject"], sent["In-Reply-To"]) == ("Re: Hello again", "<hello@other.example>")
    assert "<p>See you <b>then</b>.</p><hr>" in sent.get_body(("html",)).get_content()  # type: ignore[union-attr]
    (filing,) = setup.filed
    assert (filing.original_id, filing.message_id, filing.mark) == (
        hello,
        sent["Message-ID"],
        sync.ANSWERED,
    )
    assert filing.raw == raw  # an IMAP mailbox: the copy for Sent
    assert setup.owner.get(url).json()["answered"] is True
    assert _audits(api) == [
        {
            "email_address": "sales@acme.example",
            "mode": "reply",
            "recipients": recipients,
            "attachments": 0,
            "attachment_bytes": 0,
        }
    ]

    setup.send_result = ["ben@other.example"]  # the server took the others
    again = _send(setup.owner, **draft, **reply_all, html="<p>Again.</p>")
    assert again.json() == {"refused": ["ben@other.example"]}


def test_sending_needs_access_a_sending_role_and_a_mailbox_that_can_send(
    api: ApiHarness, setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner, invoice = setup.owner, setup.ids["invoice"]
    draft = {
        "mode": "reply",
        "message_id": invoice,
        "to": [{"address": "client@example.com"}],
        "html": "<p>hi</p>",
    }
    analyst = _join(api, owner, "analyst@acme.example", "analyst")
    viewer = _join(api, owner, "viewer@acme.example", "viewer")
    assert _send(analyst, **draft).status_code == 404  # no access
    new = {"mode": "new", "account_id": setup.mailbox["id"], "to": draft["to"], "html": "<p>hi</p>"}
    assert _send(analyst, **new).status_code == 404
    access = f"{API}/accounts/{setup.mailbox['id']}/access"
    everyone = [m["user_id"] for m in owner.get(access).json()]
    assert owner.put(access, json={"user_ids": everyone}).status_code == 200
    assert _send(viewer, **draft).status_code == 403  # viewers only read
    assert _send(owner, **draft | {"html": "<p> </p>"}).json()["detail"] == (
        "Write your message first."
    )

    for error, status, text in (
        (SmtpRefusedError("smtp.example.com refused every recipient (550)."), 400, "refused"),
        (SmtpAuthError("smtp.example.com refused the sign-in (535)."), 400, "Reconnect"),
        (SmtpError("Couldn't connect to smtp.example.com: timed out"), 503, "wasn't sent"),
        (
            ValidationError("smtp.example.com could not be found."),
            400,
            "found. Your message wasn't",
        ),
    ):
        setup.send_result = error
        resp = _send(owner, **draft)
        assert resp.status_code == status and text in resp.json()["detail"], resp.text
    assert owner.get(f"{API}/messages/{invoice}").json()["answered"] is False
    assert setup.filed == []

    setup.send_result = []
    monkeypatch.setattr(inbox_mail_service, "SENDS_PER_HOUR", 5)  # 4 counted above
    assert _send(analyst, **draft).status_code == 200
    assert _send(analyst, **new).status_code == 429  # per mailbox, new mail too

    with api.sessions() as db:
        db.execute(update(InboxAccount).values(status=InboxAccountStatus.AUTH_FAILED))
        db.commit()
    assert "can't sign in" in _send(owner, **draft).json()["detail"]
    with api.sessions() as db:
        db.execute(
            update(InboxAccount).values(
                status=InboxAccountStatus.ACTIVE, smtp_host=None, smtp_port=None
            )
        )
        db.commit()
    assert "only read mail" in _send(owner, **draft).json()["detail"]
    with api.sessions() as db:
        db.execute(update(InboxAccount).values(provider=InboxProvider.GOOGLE))
        db.commit()
    monkeypatch.setattr(inbox_mail_service, "SENDS_PER_HOUR", 100)
    assert _send(owner, **draft).status_code == 200  # Gmail sends without SMTP
    assert setup.filed[-1].raw == b""  # and files it in Sent itself


def test_new_mail_and_forwards_carry_files_and_the_originals_attachments(
    api: ApiHarness, setup: Setup
) -> None:
    owner, invoice = setup.owner, setup.ids["invoice"]
    files = [
        ("files", ("notes.txt", b"hello", "text/plain")),
        ("files", ("pic.png", b"\x89PNG", "image/png")),
    ]
    resp = _send(
        owner,
        files,
        mode="new",
        account_id=setup.mailbox["id"],
        to=[{"name": "Ann", "address": "ann@other.example"}],
        bcc=[{"address": "boss@acme.example"}],
        subject="Hello",
        html="<p>Hi <b>Ann</b></p>",
    )
    assert resp.status_code == 200, resp.text
    (_, recipients, raw) = setup.sent[-1]
    assert recipients == ["ann@other.example", "boss@acme.example"]
    new = _parse(raw)
    assert (new["From"], new["Subject"], new["To"], new["Bcc"]) == (
        "Sales <sales@acme.example>",  # the mailbox's name: none of its Sent mail is from it
        "Hello",
        "Ann <ann@other.example>",
        "boss@acme.example",
    )
    assert new["In-Reply-To"] is None
    assert [(p.get_filename(), p.get_payload(decode=True)) for p in new.iter_attachments()] == [
        ("notes.txt", b"hello"),
        ("pic.png", b"\x89PNG"),
    ]
    assert (setup.filed[-1].original_id, setup.filed[-1].mark) == (None, None)

    forward = _send(
        owner,
        mode="forward",
        message_id=invoice,
        to=[{"address": "ben@other.example"}],
        subject="Fw: Invoice 42",
        forward_parts=["2"],
    )
    assert forward.status_code == 200, forward.text
    sent = _parse(setup.sent[-1][2])
    (attached,) = sent.iter_attachments()
    assert (attached.get_filename(), attached.get_payload(decode=True)) == (
        "Fä.pdf",
        b"%PDF-1.7 data",
    )
    assert setup.source.calls == [("examine", "INBOX"), ("fetch", [11], DOWNLOAD_LIMIT)]
    assert sent["In-Reply-To"] is None  # a forward starts a conversation of its own
    assert (
        "<b>Subject:</b> Invoice 42</p><p>The invoice</p>" in sent.get_body(("html",)).get_content()
    )  # type: ignore[union-attr]
    assert (setup.filed[-1].original_id, setup.filed[-1].mark) == (
        uuid.UUID(invoice),
        sync.FORWARDED,
    )
    marks = owner.get(f"{API}/messages/{invoice}").json()
    assert (marks["forwarded"], marks["answered"]) == (True, False)
    assert [(a["mode"], a["attachments"], a["attachment_bytes"]) for a in _audits(api)] == [
        ("new", 2, 9),
        ("forward", 1, 13),
    ]


def test_what_mail_may_hold_is_checked_before_it_goes(
    api: ApiHarness, setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner, invoice, mailbox = setup.owner, setup.ids["invoice"], setup.mailbox["id"]
    new: dict[str, Any] = {
        "mode": "new",
        "account_id": mailbox,
        "to": [{"address": "ann@other.example"}],
        "html": "<p>Hi</p>",
    }

    def detail(files: list[Any] | None = None, **draft: Any) -> str:
        resp = _send(owner, files, **new | draft)
        assert resp.status_code in (400, 404), resp.text
        return str(resp.json()["detail"])

    assert detail(to=[{"address": "not an address"}]) == (
        '"not an address" isn\'t an email address mail can go to.'
    )
    assert detail(to=[]) == "Add someone to send it to."
    many = [{"address": f"p{n}@other.example"} for n in range(30)]
    assert detail(to=many, cc=many) == "Mail can go to 50 people at most."
    assert detail(account_id=str(uuid.uuid4())) == "Mailbox not found."
    reply = {"mode": "reply", "message_id": invoice, "account_id": None}
    assert (
        detail(**reply, forward_parts=["2"]) == "Attachment not found."
    )  # only forwards take them
    assert detail(**reply | {"mode": "forward"}, forward_parts=["9"]) == "Attachment not found."
    for invalid in (
        {"to": many * 2},  # one list holds 50 at most
        {"account_id": None},  # new mail names its mailbox
        {"message_id": invoice},  # and only that
        {"forward_parts": ["2; rm"]},
    ):
        assert _send(owner, **new | invalid).status_code == 422, invalid
    assert owner.post(f"{API}/send", data={"payload": "{"}).status_code == 422

    monkeypatch.setattr(inbox_mail_service, "ATTACHMENTS_LIMIT", 10)
    eleven = [("files", ("big.bin", b"x" * 11, "application/octet-stream"))]
    assert detail(eleven).startswith("Attachments can be")
    monkeypatch.setattr(inbox_mail_service, "ATTACHMENTS_LIMIT", 100)
    monkeypatch.setattr(inbox_mail_service, "MICROSOFT_ATTACHMENTS_LIMIT", 10)
    with api.sessions() as db:
        db.execute(update(InboxAccount).values(provider=InboxProvider.MICROSOFT))
        db.commit()
    assert detail(eleven).startswith("Attachments can be")  # Graph takes less
    forward = {"mode": "forward", "message_id": invoice, "account_id": None}
    assert detail(**forward, forward_parts=["2"]).startswith("Attachments can be")  # 13 bytes
    assert setup.sent == []


class FakeSentServer(FakeFlagServer):
    def __init__(self, uidvalidity: int = 7, *, has_copy: bool = False) -> None:
        super().__init__(uidvalidity)
        self.has_copy = has_copy
        self.searched: list[tuple[str, str]] = []
        self.appended: list[tuple[str, bytes]] = []

    def examine(self, name: str) -> FolderStatus:
        self.folder = name
        return FolderStatus(self.uidvalidity, 100, None)

    def search(self, criteria: str) -> list[int]:
        self.searched.append((self.folder, criteria))
        return [9] if self.has_copy else []

    def append(self, name: str, raw: bytes) -> None:
        self.appended.append((name, raw))


def test_sent_mail_is_filed_in_sent_and_its_message_marked(api: ApiHarness, setup: Setup) -> None:
    invoice, sent_id = uuid.UUID(setup.ids["invoice"]), setup.ids["sent"]
    account, mail_id = uuid.UUID(setup.mailbox["id"]), "<r1.2@acme.example>"
    with api.sessions() as db:
        db.execute(
            update(InboxFolder)
            .where(InboxFolder.id == uuid.UUID(sent_id))
            .values(last_synced_at=NOW)
        )
        db.commit()

    def file(server: FakeSentServer, **kw: Any) -> FakeSentServer:
        sync.file_sent(api.sessions, kw.pop("to", account), mail_id, b"raw", lambda _: server, **kw)
        return server

    answered = file(FakeSentServer(), original_id=invoice, mark=sync.ANSWERED)
    assert answered.searched == [("Sent", 'HEADER Message-ID "<r1.2@acme.example>"')]
    assert answered.appended == [("Sent", b"raw")]
    assert answered.stored == [("INBOX", [11], "\\Answered", True)]
    with api.sessions() as db:
        sent = db.get(InboxFolder, uuid.UUID(sent_id))
        assert sent is not None and sent.last_synced_at is None  # copied at the next sync

    # The server kept its own copy (Gmail's SMTP server does); a forward is marked so.
    kept = file(FakeSentServer(has_copy=True), original_id=invoice, mark=sync.FORWARDED)
    assert kept.appended == [] and kept.stored == [("INBOX", [11], "$Forwarded", True)]
    renumbered = file(FakeSentServer(uidvalidity=8), original_id=invoice, mark=sync.ANSWERED)
    assert renumbered.appended == [("Sent", b"raw")] and renumbered.stored == []  # UID unsure
    new = file(FakeSentServer())  # new mail: no message to mark
    assert new.appended == [("Sent", b"raw")] and new.stored == []
    gone = file(FakeSentServer(), original_id=uuid.uuid4(), mark=sync.ANSWERED)  # deleted since
    assert gone.appended == [("Sent", b"raw")] and gone.stored == []
    removed = file(FakeSentServer(), to=uuid.uuid4())  # the mailbox was removed since
    assert removed.appended == [] and removed.searched == []

    for bad in ({"to": account, "mark": "\\Deleted"}, {"to": account, "mark": "x) (\\Seen"}):
        with pytest.raises(ValueError):  # it goes into an IMAP command
            file(FakeSentServer(), original_id=invoice, **bad)
    with pytest.raises(ValueError):
        sync.file_sent(api.sessions, account, '<x@y> OR ALL "', b"raw", lambda _: FakeSentServer())

    with api.sessions() as db:
        db.execute(update(InboxAccount).values(provider=InboxProvider.GOOGLE))
        db.commit()
    gmail = file(FakeSentServer(), original_id=invoice, mark=sync.ANSWERED)  # filed by Gmail
    assert gmail.searched == [] and gmail.appended == []
    assert gmail.stored == [("INBOX", [11], "\\Answered", True)]


def test_signatures_are_each_members_own_for_each_mailbox(api: ApiHarness, setup: Setup) -> None:
    owner, mailbox = setup.owner, setup.mailbox["id"]
    url = f"{API}/signatures/{mailbox}"
    assert owner.get(f"{API}/signatures").json() == [{"account_id": mailbox, "html": ""}]
    resp = owner.put(
        url,
        json={
            "html": "<p>Olivia <b>Owner</b></p><script>steal()</script>"
            '<img src="http://tracker.example/p.png"><img src="https://acme.example/logo.png">'
        },
    )
    assert resp.status_code == 200, resp.text
    html = resp.json()["html"]
    assert html.startswith("<p>Olivia <b>Owner</b></p>") and "steal" not in html
    assert "tracker.example" not in html and 'src="https://acme.example/logo.png"' in html
    assert owner.get(f"{API}/signatures").json() == [{"account_id": mailbox, "html": html}]

    analyst = _join(api, owner, "analyst@acme.example", "analyst")
    viewer = _join(api, owner, "viewer@acme.example", "viewer")
    assert analyst.put(url, json={"html": "<p>Ann</p>"}).status_code == 404  # no access
    assert analyst.get(f"{API}/signatures").json() == []
    access = f"{API}/accounts/{mailbox}/access"
    everyone = [m["user_id"] for m in owner.get(access).json()]
    assert owner.put(access, json={"user_ids": everyone}).status_code == 200
    assert analyst.get(f"{API}/signatures").json() == [{"account_id": mailbox, "html": ""}]
    assert analyst.put(url, json={"html": "<p>Ann Analyst</p>"}).json()["html"] == (
        "<p>Ann Analyst</p>"
    )
    assert owner.get(f"{API}/signatures").json()[0]["html"] == html  # each has their own
    assert viewer.get(f"{API}/signatures").status_code == 403  # viewers don't write mail
    assert viewer.put(url, json={"html": "<p>V</p>"}).status_code == 403
    assert owner.put(url, json={"html": "<p> </p>"}).json()["html"] == ""  # none
    assert owner.put(url, json={"html": "x" * 20_481}).status_code == 422


def test_address_suggestions_come_from_mail_the_member_may_read(
    api: ApiHarness, setup: Setup
) -> None:
    with api.sessions() as db:
        db.execute(
            update(InboxMessage)
            .where(InboxMessage.id == uuid.UUID(setup.ids["reply"]))
            .values(
                to_addresses=[{"name": "Priya Patel", "address": "priya@client.example"}]
                + [{"name": None, "address": f"z{n}@x.example"} for n in range(10)]
            )
        )
        db.commit()

    def suggest(text: str, client: TestClient | None = None) -> list[dict[str, Any]]:
        resp = (client or setup.owner).get(f"{API}/contacts", params={"q": text})
        assert resp.status_code == 200, resp.text
        return resp.json()  # type: ignore[no-any-return]

    priya = [{"name": "Priya Patel", "address": "priya@client.example"}]
    assert suggest("pat") == priya  # a word of the name
    assert suggest("PRI") == priya
    assert suggest("an") == [{"name": "Ann", "address": "ann@other.example"}]  # a sender
    # The newest of a sender's mail (the copy in Sent, an hour after the others).
    assert suggest("client@") == [{"name": "Client", "address": "client@example.com"}]
    assert suggest("sales") == []  # recipients count only from Sent folders
    assert len(suggest("z")) == 8
    assert suggest("%") == suggest("") == []  # no wildcards
    analyst = _join(api, setup.owner, "analyst@acme.example", "analyst")
    assert suggest("an", analyst) == []  # no access to the mailbox


def _act(setup: Setup, action: str, names: list[str], **body: object) -> Any:
    ids = [setup.ids[name] for name in names]
    return setup.owner.post(f"{API}/messages/actions", json={"ids": ids, "action": action} | body)


def _add_folders(api: ApiHarness, setup: Setup, *folders: tuple[str, InboxFolderRole]) -> None:
    with api.sessions() as db:
        account = db.get(InboxAccount, uuid.UUID(setup.mailbox["id"]))
        assert account is not None
        for name, role in folders:
            folder = InboxFolder(
                organization_id=account.organization_id,
                account_id=account.id,
                name=name,
                display_name=name,
                role=role,
                uidvalidity=7,
                last_synced_at=NOW,
            )
            db.add(folder)
            db.flush()
            setup.ids[name.lower()] = str(folder.id)
        db.commit()


def _place(api: ApiHarness, message_id: str) -> tuple[str, int] | None:
    """Where our copy of a message is: its folder's name on the server, and its UID there."""
    with api.sessions() as db:
        row = db.execute(
            select(InboxFolder.name, InboxMessage.uid)
            .join(InboxFolder, InboxFolder.id == InboxMessage.folder_id)
            .where(InboxMessage.id == uuid.UUID(message_id))
        ).first()
    return (row[0], row[1]) if row else None


def test_marks_change_many_messages_and_are_pushed_once_per_mailbox(setup: Setup) -> None:
    read = _act(setup, "read", ["invoice", "meeting", "hello"])
    assert read.status_code == 200 and read.json() == {"changed": 2}  # the meeting was read
    ((pushed, fields),) = setup.pushed
    assert set(pushed) == {uuid.UUID(setup.ids["invoice"]), uuid.UUID(setup.ids["hello"])}
    assert fields == ["seen"]
    assert _act(setup, "flag", ["invoice", "meeting"]).json() == {"changed": 1}
    assert setup.pushed[-1] == ([uuid.UUID(setup.ids["invoice"])], ["flagged"])
    assert _act(setup, "unread", ["hello"]).json() == {"changed": 1}
    hello = setup.owner.get(f"{API}/messages/{setup.ids['hello']}").json()
    assert hello["seen"] is False
    assert setup.server.closed == 0  # marks reach the server in the background

    url = f"{API}/messages/actions"
    missing = [setup.ids["invoice"], str(uuid.uuid4())]
    assert setup.owner.post(url, json={"ids": missing, "action": "read"}).status_code == 404
    too_many = [str(uuid.uuid4()) for _ in range(201)]
    assert setup.owner.post(url, json={"ids": too_many, "action": "read"}).status_code == 422
    odd = {"ids": [setup.ids["invoice"]], "action": "explode"}
    assert setup.owner.post(url, json=odd).status_code == 422


def test_delete_moves_mail_to_trash_and_deletes_it_forever_from_there(
    api: ApiHarness, setup: Setup
) -> None:
    _add_folders(api, setup, ("Trash", InboxFolderRole.TRASH))
    deleted = _act(setup, "delete", ["invoice", "hello", "reply"])
    assert deleted.status_code == 200 and deleted.json() == {"changed": 3}
    assert setup.server.calls == [
        ("move", "INBOX", [11, 13], "Trash"),
        ("move", "Sent", [5], "Trash"),
    ]
    assert setup.server.closed == 1  # one sign-in for the mailbox
    # Our copy follows, under the UIDs the server gave them, with all it had.
    assert _place(api, setup.ids["invoice"]) == ("Trash", 100)
    assert _place(api, setup.ids["hello"]) == ("Trash", 101)
    assert _place(api, setup.ids["reply"]) == ("Trash", 102)
    assert setup.subjects(folder_id=setup.ids["trash"]) == [
        "Re: Invoice 42",
        "Hello again",
        "Invoice 42",
    ]
    assert setup.subjects() == ["Meeting on Monday"]
    # Moved to Trash by hand (Move to..., or dragged there), it is deleted all the same.
    to_trash = _act(setup, "move", ["meeting"], folder_id=setup.ids["trash"])
    assert to_trash.json() == {"changed": 1}
    invoice = setup.owner.get(f"{API}/messages/{setup.ids['invoice']}").json()
    assert invoice["folder"] == "Trash" and invoice["attachments"][0]["filename"] == "Fä.pdf"

    # Mail already in Trash stays there; deleting it forever is a separate, explicit action.
    setup.server.calls.clear()
    assert _act(setup, "delete", ["invoice"]).json() == {"changed": 0}
    assert setup.server.calls == []
    assert _act(setup, "delete_forever", ["invoice", "hello"]).json() == {"changed": 2}
    assert setup.server.calls == [("delete_forever", "Trash", [100, 101])]
    assert setup.owner.get(f"{API}/messages/{setup.ids['invoice']}").status_code == 404

    with api.sessions() as db:
        audit = db.scalars(select(AuditLog.details).where(AuditLog.action == "inbox.mail_deleted"))
        assert sorted((d["folder"], d["count"], d["forever"]) for d in audit) == [
            ("Inbox", 1, False),
            ("Inbox", 2, False),
            ("Sent", 1, False),
            ("Trash", 2, True),
        ]


def test_junk_and_not_junk_and_mail_the_server_gave_no_new_uid(
    api: ApiHarness, setup: Setup
) -> None:
    _add_folders(api, setup, ("Junk", InboxFolderRole.JUNK))
    setup.server.copyuid = None  # the server didn't say where the mail went
    assert _act(setup, "junk", ["invoice"]).json() == {"changed": 1}
    assert setup.server.calls == [("move", "INBOX", [11], "Junk")]
    assert _place(api, setup.ids["invoice"]) is None  # copied there again at the next sync
    with api.sessions() as db:
        junk = db.get(InboxFolder, uuid.UUID(setup.ids["junk"]))
        assert junk is not None and junk.last_synced_at is None
        # A sync already copied the next one there, under the UID the move will report.
        synced = InboxMessage(
            organization_id=junk.organization_id,
            account_id=junk.account_id,
            folder_id=junk.id,
            uid=101,
            subject="Hello again",
            received_at=NOW,
            size=500,
        )
        db.add(synced)
        db.commit()
        setup.ids["synced"] = str(synced.id)
    setup.server.copyuid = 7
    assert _act(setup, "junk", ["hello"]).json() == {"changed": 1}
    assert _place(api, setup.ids["hello"]) is None  # the sync's copy stands for it
    assert setup.subjects(folder_id=setup.ids["junk"]) == ["Hello again"]

    setup.server.copyuid = 9  # another UIDVALIDITY than ours: the new UIDs can't be used
    assert _act(setup, "junk", ["meeting"]).json() == {"changed": 1}
    assert _place(api, setup.ids["meeting"]) is None

    setup.server.copyuid = 7
    setup.server.calls.clear()
    assert _act(setup, "not_junk", ["synced", "reply"]).json() == {"changed": 2}
    assert setup.server.calls == [
        ("move", "Junk", [101], "INBOX"),
        ("move", "Sent", [5], "INBOX"),
    ]
    assert _place(api, setup.ids["synced"]) == ("INBOX", 103)
    assert _act(setup, "not_junk", ["synced"]).json() == {"changed": 0}  # in the Inbox now


def test_archive_uses_the_archive_folder_or_gmails_all_mail(api: ApiHarness, setup: Setup) -> None:
    refused = _act(setup, "archive", ["invoice"])
    assert refused.status_code == 400 and "has no Archive folder" in refused.json()["detail"]
    assert setup.server.closed == 0  # refused before signing in

    with api.sessions() as db:
        db.execute(update(InboxAccount).values(provider=InboxProvider.GOOGLE))
        db.commit()
    setup.server.all_mail = "[Gmail]/All Mail"
    assert _act(setup, "archive", ["invoice"]).json() == {"changed": 1}
    assert setup.server.calls == [("move", "INBOX", [11], "[Gmail]/All Mail")]
    assert _place(api, setup.ids["invoice"]) is None  # All Mail isn't copied
    setup.server.all_mail = None
    assert _act(setup, "archive", ["hello"]).status_code == 400

    _add_folders(api, setup, ("Archive", InboxFolderRole.ARCHIVE))
    setup.server.calls.clear()
    assert _act(setup, "archive", ["hello"]).json() == {"changed": 1}
    assert setup.server.calls == [("move", "INBOX", [13], "Archive")]
    assert _place(api, setup.ids["hello"]) == ("Archive", 101)


def test_moves_stay_in_the_mailbox_and_what_was_done_stays_done(
    api: ApiHarness, setup: Setup
) -> None:
    _add_folders(api, setup, ("Projects", InboxFolderRole.OTHER))
    other = _connect(setup.owner, email_address="support@acme.example")
    with api.sessions() as db:
        support = db.get(InboxAccount, uuid.UUID(other["id"]))
        assert support is not None
        elsewhere = InboxFolder(
            organization_id=support.organization_id,
            account_id=support.id,
            name="INBOX",
            display_name="Inbox",
            role=InboxFolderRole.INBOX,
            uidvalidity=7,
        )
        db.add(elsewhere)
        db.commit()
        setup.ids["elsewhere"] = str(elsewhere.id)
    for folder_id in (setup.ids["elsewhere"], str(uuid.uuid4()), None):
        moved = _act(setup, "move", ["invoice"], folder_id=folder_id)
        assert moved.status_code == 400 and "its own mailbox" in moved.json()["detail"]

    to_projects = {"folder_id": setup.ids["projects"]}
    assert _act(setup, "move", ["invoice"], **to_projects).json() == {"changed": 1}
    assert _place(api, setup.ids["invoice"]) == ("Projects", 100)

    setup.server.uidvalidity = 8  # the server renumbered its folders: our UIDs mean nothing
    renumbered = _act(setup, "move", ["hello"], **to_projects)
    assert renumbered.status_code == 409 and _place(api, setup.ids["hello"]) == ("INBOX", 13)
    setup.server.uidvalidity = 7

    setup.server.broken = "Sent"  # the Inbox's mail moves, then Sent fails
    failed = _act(setup, "move", ["hello", "reply"], **to_projects)
    assert failed.status_code == 503 and "timed out" in failed.json()["detail"]
    assert _place(api, setup.ids["hello"]) == ("Projects", 101)
    assert _place(api, setup.ids["reply"]) == ("Sent", 5)

    def refuse(_: InboxAccount) -> FakeMailServer:
        raise ImapAuthError("refused")

    setup.mail_opener = refuse
    signed_out = _act(setup, "move", ["reply"], **to_projects)
    assert signed_out.status_code == 400 and "Reconnect the mailbox" in signed_out.json()["detail"]

    setup.mail_opener = lambda _: setup.server
    setup.server.broken, setup.server.calls = "", []
    for status, words in (
        (InboxAccountStatus.PAUSED, "is paused"),
        (InboxAccountStatus.AUTH_FAILED, "can't sign in"),
    ):
        with api.sessions() as db:
            db.execute(update(InboxAccount).values(status=status))
            db.commit()
        refused = _act(setup, "delete_forever", ["reply"])
        assert refused.status_code == 400 and words in refused.json()["detail"]
    assert setup.server.calls == [] and _place(api, setup.ids["reply"]) == ("Sent", 5)


DAY = timedelta(days=1)


def test_scheduled_mail_goes_out_once_when_due_even_if_the_original_is_gone(
    api: ApiHarness, setup: Setup
) -> None:
    owner, invoice = setup.owner, setup.ids["invoice"]
    draft = {
        "mode": "forward",
        "message_id": invoice,
        "to": [{"name": "Ben", "address": "ben@other.example"}],
        "bcc": [{"address": "boss@acme.example"}],
        "subject": "Fw: Invoice 42",
        "html": "<p>For Monday</p>",
        "forward_parts": ["2"],
    }
    resp = _schedule(owner, [("files", ("notes.txt", b"hello", "text/plain"))], **draft)
    assert resp.status_code == 201, resp.text
    (row,) = owner.get(f"{API}/scheduled").json()
    assert row == resp.json()
    assert (row["recipients"], row["attachments"], row["status"], row["body_text"]) == (
        ["ben@other.example", "boss@acme.example"],
        2,
        "waiting",
        "For Monday",
    )
    assert _run_due(api, setup) == 0
    assert setup.sent == []

    with api.sessions() as db:
        db.delete(db.get_one(InboxMessage, uuid.UUID(invoice)))
        db.commit()
    assert _run_due(api, setup, DAY) == 1
    ((_, recipients, raw),) = setup.sent  # once, though its task ran twice
    assert recipients == ["ben@other.example", "boss@acme.example"]
    sent = _parse(raw)
    assert [p.get_filename() for p in sent.iter_attachments()] == ["notes.txt", "Fä.pdf"]
    assert datetime.now(UTC) - sent["Date"].datetime < timedelta(minutes=1)  # not when written
    assert (setup.filed[0].message_id, setup.filed[0].original_id) == (sent["Message-ID"], None)
    assert [(a["mode"], a["attachments"]) for a in _audits(api)] == [("forward", 2)]
    assert owner.get(f"{API}/scheduled").json() == []


def test_scheduled_mail_can_be_moved_sent_now_or_cancelled_by_its_writer(
    api: ApiHarness, setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = setup.owner
    draft: dict[str, Any] = {
        "mode": "reply",
        "message_id": setup.ids["hello"],
        "to": [{"address": "ann@other.example"}],
        "html": "<p>Hi</p>",
    }
    now = datetime.now(UTC)
    for send_at in (now - timedelta(minutes=1), now + timedelta(days=400)):
        assert _schedule(owner, **draft, send_at=send_at).status_code == 400
    assert _schedule(owner, **draft | {"to": []}).json()["detail"] == "Add someone to send it to."
    first, second = (_schedule(owner, **draft).json()["id"] for _ in range(2))
    monkeypatch.setattr(inbox_mail_service, "MAX_SCHEDULED", 2)
    assert "at most" in _schedule(owner, **draft).json()["detail"]

    # A colleague who reads the same mailbox neither sees nor changes it.
    colleague = _join(api, owner, "analyst@acme.example", "analyst")
    access = f"{API}/accounts/{setup.mailbox['id']}/access"
    everyone = [m["user_id"] for m in owner.get(access).json()]
    owner.put(access, json={"user_ids": everyone})
    assert colleague.get(f"{API}/scheduled").json() == []
    assert colleague.delete(f"{API}/scheduled/{first}").status_code == 404
    assert colleague.patch(f"{API}/scheduled/{first}", json={"send_at": None}).status_code == 404

    later = (now + 3 * DAY).isoformat()
    assert owner.patch(f"{API}/scheduled/{first}", json={"send_at": later}).status_code == 204
    past = (now - DAY).isoformat()
    assert owner.patch(f"{API}/scheduled/{first}", json={"send_at": past}).status_code == 400
    assert owner.delete(f"{API}/scheduled/{second}").status_code == 204
    assert _run_due(api, setup, DAY) == 0
    assert setup.queued == []
    assert owner.patch(f"{API}/scheduled/{first}", json={"send_at": None}).status_code == 204
    assert setup.queued == [uuid.UUID(first)]
    assert owner.get(f"{API}/scheduled").json()[0]["status"] == "sending"  # due
    assert _run_due(api, setup) == 1
    assert len(setup.sent) == 1
    assert owner.get(f"{API}/messages/{setup.ids['hello']}").json()["answered"] is True
    assert owner.delete(f"{API}/scheduled/{first}").status_code == 404


def test_scheduled_mail_that_does_not_go_out_says_why_and_is_never_sent_twice(
    api: ApiHarness, setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = setup.owner
    url = f"{API}/scheduled"
    draft = {
        "mode": "new",
        "account_id": setup.mailbox["id"],
        "to": [{"address": "ann@other.example"}],
        "html": "<p>Hi</p>",
    }

    def outcome(result: list[str] | Exception) -> tuple[str, str]:
        """Schedule it, let it come due, and remove it again."""
        setup.send_result = result
        scheduled_id = _schedule(owner, **draft).json()["id"]
        assert _run_due(api, setup, DAY) == 1
        assert _run_due(api, setup, DAY) == 0  # never by itself again
        (row,) = owner.get(url).json()
        if row["status"] == "partly":
            resend = owner.patch(f"{url}/{scheduled_id}", json={"send_at": None})
            assert resend.status_code == 409
        assert owner.delete(f"{url}/{scheduled_id}").status_code == 204
        return row["status"], row["error"]

    status, error = outcome(SmtpAuthError("smtp.example.com refused the sign-in."))
    assert status == "failed" and "Reconnect the mailbox" in error
    status, error = outcome(SmtpError("Couldn't connect to smtp.example.com."))
    assert status == "failed" and "wasn't sent" in error
    status, error = outcome(SmtpUnsureError("Lost the connection to smtp.example.com."))
    assert status == "unsure" and "Look in Sent" in error
    assert setup.sent == [] and setup.filed == []
    status, error = outcome(["ann@other.example"])
    assert status == "partly" and "refused ann@other.example" in error
    setup.send_result = []

    # Over the mailbox's hourly limit it waits instead.
    monkeypatch.setattr(inbox_mail_service, "SENDS_PER_HOUR", 100)
    scheduled_id = _schedule(owner, **draft).json()["id"]
    monkeypatch.setattr(inbox_mail_service, "SENDS_PER_HOUR", 0)
    assert _run_due(api, setup, DAY) == 1
    assert _run_due(api, setup) == 1
    monkeypatch.setattr(inbox_mail_service, "SENDS_PER_HOUR", 100)

    # A worker that dies while sending: the mail may be out, so it isn't sent again.
    def crash(account: InboxAccount, mail: Mail) -> list[str]:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        inbox_mail_service.send_scheduled(
            api.sessions,
            uuid.UUID(scheduled_id),
            send=crash,
            file=setup.filed.append,
            limiter=api.limiter,
        )
    assert owner.get(url).json()[0]["status"] == "sending"
    assert owner.delete(f"{url}/{scheduled_id}").status_code == 409
    sent = len(setup.sent)
    assert _run_due(api, setup, timedelta(hours=1)) == 0
    assert owner.get(url).json()[0]["status"] == "unsure"
    assert len(setup.sent) == sent
    assert owner.patch(f"{url}/{scheduled_id}", json={"send_at": None}).status_code == 204
    assert _run_due(api, setup) == 1  # its writer asked for it
    assert len(setup.sent) == sent + 1


def test_scheduled_mail_of_someone_who_lost_access_stays_unsent(
    api: ApiHarness, setup: Setup
) -> None:
    owner = setup.owner
    writer = _join(api, owner, "analyst@acme.example", "analyst")
    access = f"{API}/accounts/{setup.mailbox['id']}/access"
    members = {m["email"]: m["user_id"] for m in owner.get(access).json()}
    everyone, only_owner = list(members.values()), [members["owner@acme.example"]]
    owner.put(access, json={"user_ids": everyone})
    draft = {
        "mode": "new",
        "account_id": setup.mailbox["id"],
        "to": [{"address": "ann@other.example"}],
        "html": "<p>Hi</p>",
    }

    assert _schedule(writer, **draft).status_code == 201
    owner.put(access, json={"user_ids": only_owner})
    assert _run_due(api, setup, DAY) == 1
    (row,) = writer.get(f"{API}/scheduled").json()
    assert (row["status"], row["error"]) == (
        "failed",
        "You no longer have access to this mailbox.",
    )

    owner.put(access, json={"user_ids": everyone})
    (member,) = (
        m
        for m in owner.get("/api/v1/organizations/current/members").json()
        if m["email"] == "analyst@acme.example"
    )
    url = f"/api/v1/organizations/current/members/{member['id']}"
    assert owner.patch(url, json={"role": "viewer"}).status_code == 200
    resend = {"send_at": None}
    assert writer.patch(f"{API}/scheduled/{row['id']}", json=resend).status_code == 403
    assert owner.patch(url, json={"role": "analyst"}).status_code == 200
    assert _schedule(writer, **draft).status_code == 201
    with api.sessions() as db:  # a platform admin turns the account off
        db.execute(update(User).where(User.email == "analyst@acme.example").values(is_active=False))
        db.commit()
    assert _run_due(api, setup, DAY) == 1
    with api.sessions() as db:
        assert set(db.scalars(select(InboxScheduledMail.status))) == {ScheduledStatus.FAILED}

    assert owner.delete(url).status_code in (200, 204)  # leaves: the mail goes too
    with api.sessions() as db:
        assert db.scalar(select(InboxScheduledMail.id)) is None
    assert setup.sent == []
