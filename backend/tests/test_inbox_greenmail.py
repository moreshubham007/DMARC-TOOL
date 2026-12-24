"""The real IMAP and SMTP clients against GreenMail, a test mail server, in Docker.

Skipped unless it runs:
    docker run -d --name inbox-greenmail -p 3993:3993 -p 465:3465 -e GREENMAIL_OPTS="\
-Dgreenmail.setup.test.all -Dgreenmail.hostname=0.0.0.0 \
-Dgreenmail.users=sales:secret@acme.test -Dgreenmail.users.login=email" greenmail/standalone:2.1.3

GreenMail's certificate is self-signed, so most tests turn certificate checks off; the
first two prove they are on by default.
"""

import email
import imaplib
import os
import socket
import ssl
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from email import policy
from email.message import EmailMessage

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.database.models import InboxAccount, InboxMessage, Organization
from app.database.models.enums import InboxAccountStatus, InboxFolderRole, InboxProvider
from app.inbox import reply as reply_mail
from app.inbox import sync
from app.inbox.imap_client import (
    MAX_MESSAGE_BYTES,
    ImapAuthError,
    ImapClient,
    ImapError,
    parse_list,
    quote,
)
from app.inbox.mime import find_attachment, parse_message
from app.inbox.smtp import SmtpError, check_login, deliver, open_smtp
from app.services.inbox_mail_service import DOWNLOAD_LIMIT

HOST = "127.0.0.1"
IMAPS, SMTPS = 3993, 465
USER, PASSWORD = "sales@acme.test", "secret"


def _running() -> bool:
    try:
        socket.create_connection((HOST, IMAPS), timeout=1).close()
        return True
    except OSError:
        return False


pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not _running(), reason="GreenMail is not running (see the docstring)"),
]


def _insecure() -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


def _open() -> ImapClient:
    return ImapClient.open(
        "localhost", [HOST], IMAPS, username=USER, password=PASSWORD, context=_insecure()
    )


def _append(conn: imaplib.IMAP4, subject: str, *, folder: str = "INBOX", flags: str = "") -> None:
    msg = EmailMessage()
    msg["From"] = "Client <client@example.com>"
    msg["To"] = USER
    msg["Subject"] = subject
    msg.set_content(f"Body of {subject}")
    typ, _ = conn.append(
        quote(folder), flags, imaplib.Time2Internaldate(time.time()), msg.as_bytes()
    )
    assert typ == "OK"


@pytest.fixture
def server() -> Iterator[imaplib.IMAP4_SSL]:
    """A direct connection for arranging the mailbox, every folder emptied first.

    Emptied, not deleted: GreenMail crashes deleting a folder a signed-out session had open.
    """
    conn = imaplib.IMAP4_SSL(HOST, IMAPS, ssl_context=_insecure())
    conn.login(USER, PASSWORD)
    for folder in parse_list(conn.list()[1]):
        conn.select(quote(folder.name))
        if conn.search(None, "ALL")[1][0]:
            conn.store("1:*", "+FLAGS", "\\Deleted")
            conn.expunge()
    conn.select("INBOX")
    yield conn
    conn.logout()


def test_certificates_are_checked_by_default(server: imaplib.IMAP4_SSL) -> None:
    with pytest.raises(ImapError, match="CERTIFICATE_VERIFY_FAILED"):
        ImapClient.open("localhost", [HOST], IMAPS, username=USER, password=PASSWORD)
    with pytest.raises(SmtpError, match="CERTIFICATE_VERIFY_FAILED"):
        check_login("localhost", [HOST], SMTPS, username=USER, password=PASSWORD)


def test_a_wrong_password_is_refused(server: imaplib.IMAP4_SSL) -> None:
    with pytest.raises(ImapAuthError, match="refused the sign-in"):
        ImapClient.open(
            "localhost", [HOST], IMAPS, username=USER, password="wrong", context=_insecure()
        )


def test_the_client_lists_examines_searches_and_fetches_without_marking_read(
    server: imaplib.IMAP4_SSL,
) -> None:
    server.create(quote("Sent Items"))
    _append(server, "first", flags="(\\Seen)")
    _append(server, "second")

    client = _open()
    try:
        roles = {f.display_name: f.role for f in client.list_folders()}
        assert roles["Inbox"] == InboxFolderRole.INBOX
        assert roles["Sent Items"] == InboxFolderRole.SENT
        status = client.examine("INBOX")
        uids = client.search(f"SINCE {sync.imap_date(datetime.now(UTC) - timedelta(days=1))}")
        assert len(uids) == 2 and status.uidnext > uids[-1]
        messages = client.fetch(uids)
        assert [parse_message(m.raw).subject for m in messages] == ["first", "second"]
        assert [m.flags for m in messages] == [frozenset({"\\seen"}), frozenset()]
        assert all(m.received_at and m.size > 0 for m in messages)
        assert client.flags(f"{uids[0]}:*") == {
            uids[0]: frozenset({"\\seen"}),
            uids[1]: frozenset(),
        }
    finally:
        client.close()

    server.select("INBOX")
    assert server.search(None, "UNSEEN")[1][0] == b"2"  # still unread after the fetch


def test_flags_are_changed_and_a_download_fetches_the_whole_message(
    server: imaplib.IMAP4_SSL,
) -> None:
    payload = os.urandom(3_000_000)  # past the 2 MB the sync copies
    msg = EmailMessage()
    msg["From"] = "Client <client@example.com>"
    msg["Subject"] = "with a file"
    msg.set_content("The file is attached.")
    msg.add_attachment(payload, maintype="application", subtype="zip", filename="big.zip")
    typ, _ = server.append("INBOX", "", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
    assert typ == "OK"

    client = _open()
    try:
        client.select("INBOX")
        (uid,) = client.search("ALL")
        client.store([uid], "\\Seen", True)
        client.store([uid], "\\Flagged", True)
        client.store([uid], "\\Flagged", False)
        assert client.flags(str(uid)) == {uid: frozenset({"\\seen"})}
        (cut,) = client.fetch([uid])
        (whole,) = client.fetch([uid], limit=DOWNLOAD_LIMIT)
    finally:
        client.close()
    assert len(cut.raw) == MAX_MESSAGE_BYTES < len(whole.raw)
    assert find_attachment(whole.raw, "2") == (payload, "big.zip", "application/zip")


def _account(session_factory: sessionmaker[Session]) -> uuid.UUID:
    with session_factory() as db:
        org = Organization(name="Acme", slug="acme")
        db.add(org)
        db.flush()
        account = InboxAccount(
            organization_id=org.id,
            provider=InboxProvider.IMAP,
            email_address=USER,
            imap_host="localhost",
            username=USER,
            credentials_encrypted=b"unused: the opener signs in",
        )
        db.add(account)
        db.commit()
        return account.id


def _sync(session_factory: sessionmaker[Session], account_id: uuid.UUID, at: datetime) -> None:
    sync.sync_account(
        session_factory, account_id, lambda _: _open(), history_days=90, now=lambda: at
    )


def test_mail_is_moved_under_new_uids_and_deleted_forever(server: imaplib.IMAP4_SSL) -> None:
    server.create(quote("Trash"))
    for subject in ("one", "two", "three"):
        _append(server, subject)

    client = _open()
    try:
        assert {"MOVE", "UIDPLUS"} <= client.capabilities
        trash = client.examine("Trash")
        client.select("INBOX")
        uids = client.search("ALL")
        moved = client.move(uids[:2], "Trash")
        assert moved is not None and moved.uidvalidity == trash.uidvalidity
        assert sorted(moved.uids) == uids[:2]
        assert client.search("ALL") == uids[2:]

        # A server without MOVE: copied, then deleted here (UID EXPUNGE, from UIDPLUS).
        client.capabilities -= {"MOVE"}
        copied = client.move(uids[2:], "Trash")
        assert copied is not None and list(copied.uids) == uids[2:]
        assert client.search("ALL") == []

        client.select("Trash")
        assert client.search("ALL") == sorted([*moved.uids.values(), *copied.uids.values()])
        client.delete_forever([moved.uids[uids[0]]])
        kept = client.search("ALL")
        assert [parse_message(m.raw).subject for m in client.fetch(kept)] == ["two", "three"]
    finally:
        client.close()


def test_a_full_sync_against_a_real_server(
    server: imaplib.IMAP4_SSL, session_factory: sessionmaker[Session]
) -> None:
    _append(server, "hello")
    _append(server, "to be deleted")
    account_id = _account(session_factory)

    def run(at: datetime) -> list[tuple[str | None, bool]]:
        _sync(session_factory, account_id, at)
        with session_factory() as db:
            assert db.get(InboxAccount, account_id).status == InboxAccountStatus.ACTIVE  # type: ignore[union-attr]
            rows = db.execute(
                select(InboxMessage.subject, InboxMessage.seen).order_by(InboxMessage.uid)
            )
            return [(subject, seen) for subject, seen in rows]

    now = datetime.now(UTC)
    assert run(now) == [("hello", False), ("to be deleted", False)]

    server.select("INBOX")
    server.store("1", "+FLAGS", "\\Seen")
    server.store("2", "+FLAGS", "\\Deleted")
    server.expunge()
    _append(server, "new")
    # GreenMail has no CONDSTORE: flags and deletions are compared every 15 minutes.
    assert run(now + timedelta(minutes=16)) == [("hello", True), ("new", False)]


def test_smtp_signs_in_over_tls(server: imaplib.IMAP4_SSL) -> None:
    smtp = open_smtp(
        "localhost", [HOST], SMTPS, username=USER, password=PASSWORD, context=_insecure()
    )
    assert smtp.noop()[0] == 250
    smtp.quit()


def test_mail_goes_out_with_files_and_bcc_is_filed_in_sent_and_marks_its_message(
    server: imaplib.IMAP4_SSL, session_factory: sessionmaker[Session]
) -> None:
    server.create("Sent")
    msg = EmailMessage()
    msg["From"] = "Client <client@example.com>"
    msg["To"] = USER
    msg["Subject"] = "Invoice 42"
    msg["Message-ID"] = "<invoice42@example.com>"
    msg.set_content("Is it paid?")
    typ, _ = server.append("INBOX", "", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
    assert typ == "OK"
    account_id = _account(session_factory)
    now = datetime.now(UTC)
    _sync(session_factory, account_id, now)
    with session_factory() as db:
        message = db.scalars(select(InboxMessage).where(InboxMessage.subject == "Invoice 42")).one()

    def send(mail: reply_mail.Mail) -> None:
        smtp = open_smtp(
            "localhost", [HOST], SMTPS, username=USER, password=PASSWORD, context=_insecure()
        )
        try:
            assert deliver(smtp, "localhost", USER, mail.recipients, mail.delivered) == []
        finally:
            smtp.quit()

    reply = reply_mail.build_mail(
        own_address=USER,
        own_name="Sales",
        to=[{"name": "Client", "address": "client@example.com"}],
        cc=[],
        bcc=[{"name": None, "address": "boss@example.com"}],
        subject="Re: Invoice 42",
        html="<p>Paid <b>today</b>.</p>",
        now=now,
        original=message,
        attachments=[reply_mail.Attachment("receipt.pdf", "application/pdf", b"%PDF receipt")],
    )
    send(reply)
    for _ in range(2):  # the second run finds the first copy and adds no other
        sync.file_sent(
            session_factory,
            account_id,
            reply.message_id,
            reply.raw,
            lambda _: _open(),
            original_id=message.id,
            mark=sync.ANSWERED,
        )
    server.select("Sent", readonly=True)
    assert server.search(None, "ALL")[1][0] == b"1"
    filed = email.message_from_bytes(server.fetch(b"1", "(RFC822)")[1][0][1], policy=policy.default)
    assert filed["Bcc"] == "boss@example.com"  # the copy in Sent shows who else got it
    server.select("INBOX", readonly=True)
    assert server.search(None, "ANSWERED")[1][0] == b"1"

    # GreenMail delivered it, Bcc too, to a mailbox it makes for each new address.
    for address in ("client@example.com", "boss@example.com"):
        client = imaplib.IMAP4_SSL(HOST, IMAPS, ssl_context=_insecure())
        try:
            client.login(address, address)
            client.select("INBOX", readonly=True)
            (num,) = client.search(None, f'HEADER Message-ID "{reply.message_id}"')[1][0].split()
            raw = client.fetch(num, "(RFC822)")[1][0][1]
        finally:
            client.logout()
        received = email.message_from_bytes(raw, policy=policy.default)
        assert received["Bcc"] is None and b"boss@" not in raw  # Bcc stays a secret
        assert received["In-Reply-To"] == "<invoice42@example.com>"
        assert received["From"] == "Sales <sales@acme.test>"
        html = received.get_body(("html",)).get_content()  # type: ignore[union-attr]
        assert "<p>Paid <b>today</b>.</p><hr>" in html
        (attached,) = received.iter_attachments()
        assert attached.get_filename() == "receipt.pdf"
        assert attached.get_payload(decode=True) == b"%PDF receipt"

    forward = reply_mail.build_mail(
        own_address=USER,
        own_name="Sales",
        to=[{"name": None, "address": "ben@example.com"}],
        cc=[],
        bcc=[],
        subject="Fw: Invoice 42",
        html="",
        now=now,
        original=message,
        forward=True,
    )
    send(forward)
    sync.file_sent(
        session_factory,
        account_id,
        forward.message_id,
        forward.raw,
        lambda _: _open(),
        original_id=message.id,
        mark=sync.FORWARDED,
    )
    # The next sync copies both from Sent, and the marks (flags every 15 minutes).
    _sync(session_factory, account_id, now + timedelta(minutes=16))
    with session_factory() as db:
        rows = db.execute(
            select(InboxMessage.subject, InboxMessage.answered, InboxMessage.forwarded).order_by(
                InboxMessage.subject
            )
        )
        assert [tuple(r) for r in rows] == [
            ("Fw: Invoice 42", False, False),
            ("Invoice 42", True, True),
            ("Re: Invoice 42", False, False),
        ]
