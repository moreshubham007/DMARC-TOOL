"""The real IMAP and SMTP clients against GreenMail, a test mail server, in Docker.

Skipped unless it runs:
    docker run -d --name inbox-greenmail -p 3993:3993 -p 465:3465 -e GREENMAIL_OPTS="\
-Dgreenmail.setup.test.all -Dgreenmail.hostname=0.0.0.0 \
-Dgreenmail.users=sales:secret@acme.test -Dgreenmail.users.login=email" greenmail/standalone:2.1.3

GreenMail's certificate is self-signed, so most tests turn certificate checks off; the
first two prove they are on by default.
"""

import imaplib
import os
import socket
import ssl
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.database.models import InboxAccount, InboxMessage, Organization
from app.database.models.enums import InboxAccountStatus, InboxFolderRole, InboxProvider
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
from app.inbox.smtp import SmtpError, check_login, open_smtp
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
    """A direct connection for arranging the mailbox, emptied first."""
    conn = imaplib.IMAP4_SSL(HOST, IMAPS, ssl_context=_insecure())
    conn.login(USER, PASSWORD)
    for folder in parse_list(conn.list()[1]):
        if folder.name != "INBOX":
            conn.delete(quote(folder.name))
    conn.select("INBOX")
    if conn.search(None, "ALL")[1][0]:
        conn.store("1:*", "+FLAGS", "\\Deleted")
        conn.expunge()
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
        client.store(uid, "\\Seen", True)
        client.store(uid, "\\Flagged", True)
        client.store(uid, "\\Flagged", False)
        assert client.flags(str(uid)) == {uid: frozenset({"\\seen"})}
        (cut,) = client.fetch([uid])
        (whole,) = client.fetch([uid], limit=DOWNLOAD_LIMIT)
    finally:
        client.close()
    assert len(cut.raw) == MAX_MESSAGE_BYTES < len(whole.raw)
    assert find_attachment(whole.raw, "2") == (payload, "big.zip", "application/zip")


def test_a_full_sync_against_a_real_server(
    server: imaplib.IMAP4_SSL, session_factory: sessionmaker[Session]
) -> None:
    _append(server, "hello")
    _append(server, "to be deleted")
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

    def run(at: datetime) -> list[tuple[str | None, bool]]:
        sync.sync_account(
            session_factory, account.id, lambda _: _open(), history_days=90, now=lambda: at
        )
        with session_factory() as db:
            assert db.get(InboxAccount, account.id).status == InboxAccountStatus.ACTIVE  # type: ignore[union-attr]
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
