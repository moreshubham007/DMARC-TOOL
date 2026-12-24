"""Mailbox sync for the master inbox (app/inbox/sync.py), against a fake IMAP mailbox."""

import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from email.message import EmailMessage

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session, sessionmaker

from app.core import crypto
from app.database.models import AiSettings, InboxAccount, InboxFolder, InboxMessage, Organization
from app.database.models.enums import (
    AiStatus,
    InboxAccountStatus,
    InboxFolderRole,
    OrganizationStatus,
)
from app.inbox import sync
from app.inbox.imap_client import (
    FetchedMessage,
    FolderStatus,
    ImapAuthError,
    ImapError,
    ImapFolderError,
    RemoteFolder,
)
from app.services.retention import purge_old_inbox_mail

pytestmark = pytest.mark.integration

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)


@dataclass
class FakeMessage:
    raw: bytes
    received_at: datetime
    flags: set[str]
    modseq: int


@dataclass
class FakeFolder:
    name: str
    role: InboxFolderRole
    uidvalidity: int = 1
    uidnext: int = 1
    modseq: int = 1
    messages: dict[int, FakeMessage] = field(default_factory=dict)

    def add(
        self,
        subject: str,
        *,
        age: timedelta = timedelta(0),
        flags: set[str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> int:
        msg = EmailMessage()
        msg["From"] = "Client <client@example.com>"
        msg["Subject"] = subject
        for name, value in (headers or {}).items():
            del msg[name]
            msg[name] = value
        msg.set_content(f"Body of {subject}")
        uid, self.uidnext, self.modseq = self.uidnext, self.uidnext + 1, self.modseq + 1
        self.messages[uid] = FakeMessage(msg.as_bytes(), NOW - age, flags or set(), self.modseq)
        return uid

    def set_flags(self, uid: int, flags: set[str]) -> None:
        self.modseq += 1
        self.messages[uid].flags, self.messages[uid].modseq = flags, self.modseq


def _lower(flags: set[str]) -> frozenset[str]:
    return frozenset(f.lower() for f in flags)  # as ImapClient reports them


class FakeMailbox:
    """Just enough IMAP: the searches and fetches app/inbox/sync.py sends."""

    def __init__(self, *, condstore: bool = True) -> None:
        self.condstore = condstore
        self.folders: dict[str, FakeFolder] = {}
        self.selected: FakeFolder | None = None
        self.fetched: list[int] = []
        self.closed = False

    def folder(self, name: str, role: InboxFolderRole = InboxFolderRole.OTHER) -> FakeFolder:
        return self.folders.setdefault(name, FakeFolder(name, role))

    def list_folders(self) -> list[RemoteFolder]:
        return [RemoteFolder(f.name, f.name.title(), f.role) for f in self.folders.values()]

    def examine(self, name: str) -> FolderStatus:
        if name not in self.folders:
            raise ImapFolderError(f"no folder {name}")
        self.selected = f = self.folders[name]
        return FolderStatus(f.uidvalidity, f.uidnext, f.modseq if self.condstore else None)

    def search(self, criteria: str) -> list[int]:
        assert self.selected is not None
        messages = self.selected.messages
        uids = sorted(messages)
        tokens = criteria.split()
        while tokens:
            key = tokens.pop(0)
            if key == "UID":
                low, high = tokens.pop(0).split(":")
                top = max(messages, default=0) if high == "*" else int(high)
                lo, hi = sorted((int(low), top))  # like IMAP, n:* includes the last UID
                uids = [u for u in uids if lo <= u <= hi]
            elif key == "SINCE":
                day = datetime.strptime(tokens.pop(0), "%d-%b-%Y").date()
                uids = [u for u in uids if messages[u].received_at.date() >= day]
            else:
                raise AssertionError(f"unexpected search {criteria}")
        return uids

    def fetch(self, uids: list[int]) -> list[FetchedMessage]:
        assert self.selected is not None
        self.fetched += uids
        return [
            FetchedMessage(uid, _lower(m.flags), m.received_at, len(m.raw), m.raw)
            for uid in uids
            if (m := self.selected.messages.get(uid))
        ]

    def flags(self, uid_set: str, changed_since: int | None = None) -> dict[int, frozenset[str]]:
        assert self.selected is not None
        low = int(uid_set.split(":")[0])
        return {
            uid: _lower(m.flags)
            for uid, m in self.selected.messages.items()
            if uid >= low and (changed_since is None or m.modseq > changed_since)
        }

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def account(
    session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> InboxAccount:
    from cryptography.fernet import Fernet
    from pydantic import SecretStr

    from tests.helpers import make_settings

    settings = make_settings(mailbox_encryption_keys=SecretStr(Fernet.generate_key().decode()))
    monkeypatch.setattr(crypto, "get_settings", lambda: settings)
    with session_factory() as db:
        org = Organization(name="Acme", slug="acme")
        db.add(org)
        db.flush()
        mailbox = InboxAccount(
            organization_id=org.id,
            provider="imap",
            email_address="sales@acme.example",
            imap_host="imap.example.com",
            username="sales@acme.example",
            credentials_encrypted=crypto.encrypt("app-password"),
        )
        db.add(mailbox)
        db.commit()
        return mailbox


class Runner:
    def __init__(self, sessions: sessionmaker[Session], account: InboxAccount) -> None:
        self.sessions, self.account = sessions, account
        self.mailbox = FakeMailbox()
        self.now = NOW
        self.queued: list[uuid.UUID] = []  # replies queued for an AI summary

    def run(self, mailbox: object = None) -> None:
        def opener(_: InboxAccount) -> object:
            if isinstance(mailbox, Exception):
                raise mailbox
            return mailbox or self.mailbox

        sync.sync_account(
            self.sessions,
            self.account.id,
            opener,  # type: ignore[arg-type]
            history_days=90,
            now=lambda: self.now,
            queue_summaries=self.queued.extend,
        )

    def subjects(self, folder: str = "INBOX") -> list[str]:
        with self.sessions() as db:
            return list(
                db.scalars(
                    select(InboxMessage.subject)
                    .join(InboxFolder, InboxFolder.id == InboxMessage.folder_id)
                    .where(InboxFolder.name == folder)
                    .order_by(InboxMessage.uid)
                )
            )

    def message(self, subject: str) -> InboxMessage:
        with self.sessions() as db:
            return db.scalars(select(InboxMessage).where(InboxMessage.subject == subject)).one()

    def state(self) -> InboxAccount:
        with self.sessions() as db:
            account = db.get(InboxAccount, self.account.id)
            assert account is not None
            return account


@pytest.fixture
def runner(session_factory: sessionmaker[Session], account: InboxAccount) -> Iterator[Runner]:
    yield Runner(session_factory, account)


def test_first_sync_copies_recent_mail_newest_first_within_the_history(
    runner: Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sync, "BACKFILL_PER_RUN", 3)
    inbox = runner.mailbox.folder("INBOX", InboxFolderRole.INBOX)
    inbox.add("too old", age=timedelta(days=120))
    for n in range(1, 6):
        inbox.add(f"m{n}", age=timedelta(days=10 - n), flags={"\\Seen"} if n == 1 else set())
    sent = runner.mailbox.folder("Sent", InboxFolderRole.SENT)
    sent.add("my reply")

    runner.run()
    assert runner.subjects() == ["m3", "m4", "m5"]  # the newest first, within the budget
    assert runner.subjects("Sent") == []  # the Inbox used this run's budget
    state = runner.state()
    assert state.status == InboxAccountStatus.SYNCING  # older mail is still to copy
    assert state.last_synced_at == NOW
    assert state.sync_lease_until is None and runner.mailbox.closed

    runner.now += timedelta(minutes=1)
    runner.run()
    assert runner.subjects() == ["m1", "m2", "m3", "m4", "m5"]  # never "too old"
    assert runner.subjects("Sent") == ["my reply"]
    assert runner.state().status == InboxAccountStatus.ACTIVE
    assert runner.message("m1").seen is True and runner.message("m2").seen is False
    m5 = runner.message("m5")
    assert m5.from_address == "client@example.com" and m5.snippet == "Body of m5"


def _start_from(runner: Runner, moment: datetime) -> None:
    with runner.sessions() as db:
        db.execute(
            update(InboxAccount)
            .where(InboxAccount.id == runner.account.id)
            .values(sync_from=moment)
        )
        db.commit()


def test_a_mailbox_set_to_start_later_copies_only_mail_from_its_start(runner: Runner) -> None:
    _start_from(runner, NOW - timedelta(days=10))
    inbox = runner.mailbox.folder("INBOX", InboxFolderRole.INBOX)
    inbox.add("before the start", age=timedelta(days=12))
    inbox.add("earlier that day", age=timedelta(days=10, hours=1))
    inbox.add("after the start", age=timedelta(days=9))

    runner.run()
    assert runner.subjects() == ["after the start"]
    assert runner.state().status == InboxAccountStatus.ACTIVE  # nothing older left to copy


def test_from_now_on_copies_only_mail_that_arrives_after_connecting(runner: Runner) -> None:
    # Connected at 02:00 UTC: still the day before on a mail server at UTC-8, whose dates
    # are what SINCE compares.
    connected = datetime(2026, 6, 2, 2, 0, tzinfo=UTC)
    server_time = timezone(timedelta(hours=-8))
    _start_from(runner, connected)
    inbox = runner.mailbox.folder("INBOX", InboxFolderRole.INBOX)

    def arrives(subject: str, at: datetime) -> None:
        inbox.messages[inbox.add(subject)].received_at = at.astimezone(server_time)

    arrives("waiting already", connected - timedelta(hours=3))
    arrives("just arrived", connected + timedelta(minutes=1))
    runner.now = connected + timedelta(minutes=2)
    runner.run()
    assert runner.subjects() == ["just arrived"]

    arrives("later", connected + timedelta(minutes=5))
    runner.now += timedelta(minutes=5)
    runner.run()
    assert runner.subjects() == ["just arrived", "later"]


def test_only_new_replies_in_an_inbox_are_queued_for_an_ai_summary(runner: Runner) -> None:
    reply = {"In-Reply-To": "<offer@acme.example>"}
    inbox = runner.mailbox.folder("INBOX", InboxFolderRole.INBOX)
    archive = runner.mailbox.folder("Archive", InboxFolderRole.ARCHIVE)
    inbox.add("Re: copied", headers=reply)
    runner.run()
    inbox.add("Re: while off", headers=reply)
    runner.now += timedelta(minutes=1)
    runner.run()
    assert runner.queued == []  # AI is off

    with runner.sessions() as db:
        db.add(AiSettings(organization_id=runner.account.organization_id, enabled=True))
        db.commit()
    inbox.add("Re: pricing", headers=reply)
    inbox.add("Re: threaded", headers={"References": "<a@x.example> <offer@acme.example>"})
    inbox.add("Newsletter")
    inbox.add("Re: from us", headers=reply | {"From": "Sales <Sales@acme.example>"})
    archive.add("Re: archived", headers=reply)
    runner.now += timedelta(minutes=16)  # the archive is due again too
    runner.run()

    assert runner.subjects("Archive") == ["Re: archived"]
    assert runner.message("Re: threaded").thread_key == "<a@x.example>"  # kept with the copy
    assert runner.queued == [runner.message(s).id for s in ("Re: pricing", "Re: threaded")]
    statuses = {
        s: runner.message(s).ai_status
        for s in ("Re: copied", "Re: while off", "Newsletter", "Re: from us", "Re: archived")
    }
    assert statuses == dict.fromkeys(statuses)  # never summarized
    assert runner.message("Re: pricing").ai_status == AiStatus.PENDING


def test_new_mail_flags_and_deletions_follow_the_server(runner: Runner) -> None:
    inbox = runner.mailbox.folder("INBOX", InboxFolderRole.INBOX)
    first = inbox.add("first")
    second = inbox.add("second")
    runner.run()
    assert runner.subjects() == ["first", "second"]

    inbox.add("new")
    inbox.set_flags(first, {"\\Seen", "\\Flagged"})
    del inbox.messages[second]
    runner.now += timedelta(minutes=1)
    runner.mailbox.fetched.clear()
    runner.run()
    assert runner.mailbox.fetched == [3]  # only the new message is downloaded
    assert "new" in runner.subjects()
    assert runner.message("first").flagged is True  # CONDSTORE: flags every sync
    assert "second" in runner.subjects()  # deletions are checked every 15 minutes

    runner.now += timedelta(minutes=15)
    runner.run()
    assert runner.subjects() == ["first", "new"]


def test_without_condstore_flags_refresh_every_15_minutes(runner: Runner) -> None:
    runner.mailbox = FakeMailbox(condstore=False)
    inbox = runner.mailbox.folder("INBOX", InboxFolderRole.INBOX)
    uid = inbox.add("hello")
    runner.run()
    inbox.set_flags(uid, {"\\Answered"})
    runner.now += timedelta(minutes=1)
    runner.run()
    assert runner.message("hello").answered is False
    runner.now += timedelta(minutes=15)
    runner.run()
    assert runner.message("hello").answered is True


def test_a_renumbered_folder_is_copied_again(runner: Runner) -> None:
    inbox = runner.mailbox.folder("INBOX", InboxFolderRole.INBOX)
    inbox.add("old numbering")
    runner.run()
    inbox.uidvalidity = 2
    inbox.messages.clear()
    inbox.add("new numbering")
    runner.now += timedelta(minutes=1)
    runner.run()
    assert runner.subjects() == ["new numbering"]


def test_folders_deleted_on_the_server_are_removed_and_other_folders_wait(
    runner: Runner,
) -> None:
    runner.mailbox.folder("INBOX", InboxFolderRole.INBOX)
    archive = runner.mailbox.folder("Archive", InboxFolderRole.ARCHIVE)
    archive.add("archived")
    runner.run()
    assert runner.subjects("Archive") == ["archived"]

    archive.add("later")
    runner.now += timedelta(minutes=1)
    runner.run()
    assert runner.subjects("Archive") == ["archived"]  # other folders: every 15 minutes
    runner.now += timedelta(minutes=15)
    runner.run()
    assert runner.subjects("Archive") == ["archived", "later"]

    del runner.mailbox.folders["Archive"]
    runner.now += timedelta(minutes=1)
    runner.run()
    with runner.sessions() as db:
        assert db.scalars(select(InboxFolder.name)).all() == ["INBOX"]
    assert runner.subjects("Archive") == []


def test_a_refused_password_stops_syncing_until_reconnected(
    runner: Runner, session_factory: sessionmaker[Session]
) -> None:
    runner.run(ImapAuthError("imap.example.com refused the sign-in (Invalid credentials)."))
    state = runner.state()
    assert state.status == InboxAccountStatus.AUTH_FAILED
    assert state.last_error and "Invalid credentials" in state.last_error
    with session_factory() as db:
        assert sync.claim_due_accounts(db, NOW + timedelta(hours=1)) == []


def test_network_errors_back_off_and_are_retried(
    runner: Runner, session_factory: sessionmaker[Session]
) -> None:
    runner.run(ImapError("Couldn't connect to imap.example.com: timed out"))
    state = runner.state()
    assert state.status == InboxAccountStatus.ERROR
    assert state.last_error == "Couldn't connect to imap.example.com: timed out"
    assert state.sync_lease_until == NOW + sync.ERROR_BACKOFF
    with session_factory() as db:
        assert sync.claim_due_accounts(db, NOW + timedelta(minutes=5)) == []
        assert sync.claim_due_accounts(db, NOW + timedelta(minutes=11)) == [runner.account.id]


def test_a_mailbox_paused_during_a_run_stays_paused(
    runner: Runner, session_factory: sessionmaker[Session]
) -> None:
    runner.mailbox.folder("INBOX", InboxFolderRole.INBOX).add("x")

    class PausesWhileOpen(FakeMailbox):
        def list_folders(self) -> list[RemoteFolder]:
            with session_factory() as db:
                account = db.get(InboxAccount, runner.account.id)
                assert account is not None
                account.status = InboxAccountStatus.PAUSED
                db.commit()
            return super().list_folders()

    pausing = PausesWhileOpen()
    pausing.folders = runner.mailbox.folders
    runner.run(pausing)
    assert runner.state().status == InboxAccountStatus.PAUSED


def test_a_mailbox_is_synced_by_one_run_at_a_time(
    runner: Runner, session_factory: sessionmaker[Session]
) -> None:
    # Queued again while a run has it (its lease ran out in a slow queue): that run skips it.
    runner.mailbox.folder("INBOX", InboxFolderRole.INBOX).add("x")
    seen_by_second: list[tuple[list[str], datetime | None]] = []

    class RunsAgainWhileOpen(FakeMailbox):
        def list_folders(self) -> list[RemoteFolder]:
            runner.run()
            seen_by_second.append((runner.subjects(), runner.state().last_synced_at))
            return super().list_folders()

    first = RunsAgainWhileOpen()
    first.folders = runner.mailbox.folders
    runner.run(first)
    assert seen_by_second == [([], None)]  # copied and recorded nothing
    assert runner.subjects() == ["x"]
    assert runner.state().status == InboxAccountStatus.ACTIVE
    with session_factory() as db:  # the lock ends with its run
        held = db.scalar(
            text(
                "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory'"
                " AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
            )
        )
    assert held == 0


def test_claiming_leases_due_mailboxes_once_and_skips_paused_and_suspended(
    runner: Runner, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as db:
        assert sync.claim_due_accounts(db, NOW) == [runner.account.id]
        db.commit()
        assert sync.claim_due_accounts(db, NOW) == []  # leased
        account = db.get(InboxAccount, runner.account.id)
        assert account is not None
        account.sync_lease_until = None
        account.last_synced_at = NOW - timedelta(seconds=30)
        db.commit()
        assert sync.claim_due_accounts(db, NOW) == []  # synced too recently
        account.last_synced_at = NOW - timedelta(minutes=1)
        account.status = InboxAccountStatus.PAUSED
        db.commit()
        assert sync.claim_due_accounts(db, NOW) == []
        account.status = InboxAccountStatus.ACTIVE
        org = db.get(Organization, account.organization_id)
        assert org is not None
        org.status = OrganizationStatus.SUSPENDED
        db.commit()
        assert sync.claim_due_accounts(db, NOW) == []


def test_mail_older_than_the_history_is_deleted_daily(
    runner: Runner, session_factory: sessionmaker[Session]
) -> None:
    inbox = runner.mailbox.folder("INBOX", InboxFolderRole.INBOX)
    inbox.add("recent", age=timedelta(days=89))
    inbox.add("ageing", age=timedelta(days=60))
    runner.run()
    assert purge_old_inbox_mail(session_factory, history_days=90, now=NOW) == 0
    assert purge_old_inbox_mail(session_factory, history_days=90, now=NOW + timedelta(days=2)) == 1
    assert runner.subjects() == ["ageing"]
