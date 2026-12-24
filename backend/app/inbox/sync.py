"""Copies each connected mailbox's recent mail into the inbox tables.

Celery beat calls claim_due_accounts() every minute and queues one sync_account() run per
leased mailbox on the `mailsync` queue (app/workers/tasks.py). Only one run of a mailbox
goes at a time (_one_run), even if it was queued twice. A run:
- refreshes the folder list;
- syncs the Inbox every run and the other folders every 15 minutes: new mail by UID, flag
  changes (CONDSTORE servers, every sync), and every 15 minutes deletions (plus flags on
  servers without CONDSTORE);
- copies up to BACKFILL_PER_RUN older messages, newest first, back to the history limit
  or the mailbox's own start (`sync_from`), whichever is later.

When the organization has AI on, new replies in an Inbox are marked for a summary and
queued (app/services/ai_service.py). Copied older mail never is.

Folders are opened read-only, so a sync never changes anything on the mail server. Only
push_flags() and file_sent() write to it, and the inbox's mail actions
(app/services/inbox_mail_service.py), for what someone did in the inbox.
"""

import imaplib
import logging
import re
import time
import uuid
from collections import defaultdict
from collections.abc import Callable, Collection, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from app.core.crypto import DecryptionError
from app.database.models import AiSettings, InboxAccount, InboxFolder, InboxMessage, Organization
from app.database.models.enums import (
    AiStatus,
    InboxAccountStatus,
    InboxFolderRole,
    InboxProvider,
    OrganizationStatus,
)
from app.inbox.imap_client import (
    FetchedMessage,
    FolderStatus,
    ImapAuthError,
    ImapError,
    ImapFolderError,
    RemoteFolder,
    reason,
)
from app.inbox.mime import ParsedMessage, parse_message
from app.services.errors import ServiceError

logger = logging.getLogger(__name__)

INBOX_INTERVAL = timedelta(seconds=50)  # just under beat's minute, so no run is skipped
FOLDER_INTERVAL = timedelta(minutes=15)
LEASE = timedelta(minutes=10)
ERROR_BACKOFF = timedelta(minutes=10)
RUN_SECONDS = 240  # no new batch starts after this; the lease covers the rest
BACKFILL_PER_RUN = 200
FETCH_BATCH = 25
MAX_FOLDERS = 200
CLAIM_LIMIT = 500

SYNCABLE = (InboxAccountStatus.SYNCING, InboxAccountStatus.ACTIVE, InboxAccountStatus.ERROR)
ROLE_ORDER = {
    role: n
    for n, role in enumerate(
        [
            InboxFolderRole.INBOX,
            InboxFolderRole.SENT,
            InboxFolderRole.ARCHIVE,
            InboxFolderRole.OTHER,
            InboxFolderRole.DRAFTS,
            InboxFolderRole.JUNK,
            InboxFolderRole.TRASH,
        ]
    )
}
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


class MailboxClient(Protocol):
    condstore: bool

    def list_folders(self) -> list[RemoteFolder]: ...
    def examine(self, name: str) -> FolderStatus: ...
    def search(self, criteria: str) -> list[int]: ...
    def fetch(self, uids: list[int]) -> list[FetchedMessage]: ...
    def flags(
        self, uid_set: str, changed_since: int | None = None
    ) -> dict[int, frozenset[str]]: ...
    def close(self) -> None: ...


Opener = Callable[[InboxAccount], MailboxClient]


def _now() -> datetime:
    return datetime.now(UTC)


def imap_date(moment: datetime) -> str:
    """IMAP's date format ("5-Jan-2026"), without depending on the locale."""
    return f"{moment.day}-{_MONTHS[moment.month - 1]}-{moment.year}"


def _batches(items: list[int], size: int = FETCH_BATCH) -> Iterator[list[int]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


# --------------------------------------------------------------------------- scheduling


def claim_due_accounts(
    db: Session, now: datetime | None = None, *, only: Collection[uuid.UUID] | None = None
) -> list[uuid.UUID]:
    """Lease the mailboxes due for a sync, or `only` these whenever they last synced (a
    member asked). One already syncing keeps its lease. The caller queues one run for each."""
    now = now or _now()
    due = (
        InboxAccount.id.in_(only)
        if only is not None
        else or_(
            InboxAccount.last_synced_at.is_(None),
            InboxAccount.last_synced_at <= now - INBOX_INTERVAL,
        )
    )
    ids = list(
        db.scalars(
            select(InboxAccount.id)
            .join(Organization, Organization.id == InboxAccount.organization_id)
            .where(
                InboxAccount.status.in_(SYNCABLE),
                Organization.status == OrganizationStatus.ACTIVE,
                or_(InboxAccount.sync_lease_until.is_(None), InboxAccount.sync_lease_until <= now),
                due,
            )
            .order_by(InboxAccount.last_synced_at.asc().nulls_first())
            .limit(CLAIM_LIMIT)
            .with_for_update(of=InboxAccount, skip_locked=True)
        )
    )
    if ids:
        db.execute(
            update(InboxAccount)
            .where(InboxAccount.id.in_(ids))
            .values(sync_lease_until=now + LEASE)
        )
    return ids


# --------------------------------------------------------------------------- one run


@contextmanager
def _one_run(sessions: sessionmaker[Session], account_id: uuid.UUID) -> Iterator[Session | None]:
    """A session for a run of this mailbox, or None while another run has it.

    Leases can't promise that alone: in a slow queue a lease runs out before its run starts,
    and the mailbox is queued again. This lock lives on the run's own connection, so it ends
    with the run, even one whose worker died.
    """
    # shortcut: session-level lock, so it needs direct connections to PostgreSQL; behind a
    # pooler in transaction mode (PgBouncer), switch to a claim token checked at the start.
    key = int.from_bytes(account_id.bytes[:8], "big", signed=True)
    with sessions.kw["bind"].connect() as conn:
        with conn.begin():
            locked = conn.scalar(select(func.pg_try_advisory_lock(key)))
        if not locked:
            yield None
            return
        try:
            with sessions(bind=conn) as db:
                yield db
        finally:
            with conn.begin():
                conn.execute(select(func.pg_advisory_unlock(key)))


def sync_account(
    sessions: sessionmaker[Session],
    account_id: uuid.UUID,
    open_client: Opener,
    *,
    history_days: int,
    now: Callable[[], datetime] = _now,
    queue_summaries: Callable[[list[uuid.UUID]], None] | None = None,
) -> None:
    with _one_run(sessions, account_id) as db:
        if db is None:
            return  # another run of this mailbox is going; it records the outcome
        account = db.get(InboxAccount, account_id)
        if account is None or account.status not in SYNCABLE:
            return  # removed or paused since it was queued
        started = now()
        cutoff = started - timedelta(days=history_days)
        if account.sync_from and account.sync_from > cutoff:
            cutoff = account.sync_from  # set to start later when it was connected
        try:
            client = open_client(account)
            try:
                _sync(
                    db,
                    account,
                    client,
                    started=started,
                    cutoff=cutoff,
                    deadline=time.monotonic() + RUN_SECONDS,
                    queue_summaries=queue_summaries,
                )
            finally:
                client.close()
        except (ImapAuthError, DecryptionError) as exc:
            # As signing in left it (Microsoft replaces the refresh token), before rollback
            # reloads it: a reconnect saved since must not be marked failed.
            credentials = account.credentials_encrypted
            db.rollback()
            message = (
                "The saved sign-in can't be read anymore. Reconnect the mailbox."
                if isinstance(exc, DecryptionError)
                else str(exc)
            )
            # Only if nobody reconnected it with new details in the meantime.
            _finish(
                db,
                account_id,
                InboxAccount.credentials_encrypted == credentials,
                status=InboxAccountStatus.AUTH_FAILED,
                last_error=message[:500],
                sync_lease_until=None,
            )
            return
        except (ImapError, ServiceError) as exc:
            message = str(exc)
        except (imaplib.IMAP4.error, OSError) as exc:
            message = f"Lost the connection to {account.imap_host}: {reason(exc)}"
        except Exception:
            logger.exception("Mailbox sync failed", extra={"account_id": str(account_id)})
            message = "The sync failed unexpectedly. It will be tried again."
        else:
            copying = db.scalar(
                select(InboxFolder.id)
                .where(
                    InboxFolder.account_id == account_id,
                    InboxFolder.backfill_below_uid.is_not(None),
                )
                .limit(1)
            )
            _finish(
                db,
                account_id,
                status=InboxAccountStatus.SYNCING if copying else InboxAccountStatus.ACTIVE,
                last_error=None,
                last_synced_at=started,
                sync_lease_until=None,
            )
            return
        db.rollback()
        _finish(
            db,
            account_id,
            status=InboxAccountStatus.ERROR,
            last_error=message[:500],
            sync_lease_until=now() + ERROR_BACKOFF,
        )


def _finish(db: Session, account_id: uuid.UUID, *conditions: Any, **values: Any) -> None:
    """Record the outcome, unless the mailbox was paused or removed during the run."""
    db.execute(
        update(InboxAccount)
        .where(InboxAccount.id == account_id, InboxAccount.status.in_(SYNCABLE), *conditions)
        .values(**values)
    )
    db.commit()


def _sync(
    db: Session,
    account: InboxAccount,
    client: MailboxClient,
    *,
    started: datetime,
    cutoff: datetime,
    deadline: float,
    queue_summaries: Callable[[list[uuid.UUID]], None] | None = None,
) -> None:
    ai_on = queue_summaries is not None and db.scalar(
        select(AiSettings.enabled).where(AiSettings.organization_id == account.organization_id)
    )
    folders = _sync_folder_list(db, account, client.list_folders())
    db.commit()
    budget = BACKFILL_PER_RUN
    for folder in folders:
        if time.monotonic() > deadline:
            break
        due = (
            folder.role == InboxFolderRole.INBOX
            or folder.last_synced_at is None
            or folder.last_synced_at <= started - FOLDER_INTERVAL
            or (folder.backfill_below_uid is not None and budget > 0)
        )
        if not due:
            continue
        try:
            budget -= _sync_folder(
                db,
                account,
                client,
                folder,
                started=started,
                # A day early: SINCE compares dates in the server's timezone. Mail before the
                # cutoff itself is dropped after fetching.
                since=f"SINCE {imap_date(cutoff - timedelta(days=1))}",
                cutoff=cutoff,
                budget=budget,
                deadline=deadline,
                queue_summaries=(
                    queue_summaries if ai_on and folder.role == InboxFolderRole.INBOX else None
                ),
            )
        except ImapFolderError:
            db.rollback()
            logger.info(
                "Skipped a folder that can't be opened", extra={"account_id": str(account.id)}
            )
            continue
        db.commit()


def _sync_folder_list(
    db: Session, account: InboxAccount, remote: list[RemoteFolder]
) -> list[InboxFolder]:
    unique = {f.name: f for f in remote if len(f.name) <= 1000}
    wanted = sorted(unique.values(), key=lambda f: (ROLE_ORDER[f.role], f.display_name.lower()))
    wanted = wanted[:MAX_FOLDERS]  # shortcut: the rest are not copied; raise if customers need it
    local = {
        f.name: f
        for f in db.scalars(select(InboxFolder).where(InboxFolder.account_id == account.id))
    }
    names = {f.name for f in wanted}
    for name, gone in local.items():
        if name not in names:
            db.delete(gone)  # gone from the server; its copied mail goes with it
    folders = []
    for item in wanted:
        folder = local.get(item.name)
        if folder is None:
            folder = InboxFolder(
                organization_id=account.organization_id,
                account_id=account.id,
                name=item.name,
                display_name=item.display_name,
                role=item.role,
            )
            db.add(folder)
        else:
            folder.display_name, folder.role = item.display_name, item.role
        folders.append(folder)
    db.flush()
    return folders


def _sync_folder(
    db: Session,
    account: InboxAccount,
    client: MailboxClient,
    folder: InboxFolder,
    *,
    started: datetime,
    since: str,
    cutoff: datetime,
    budget: int,
    deadline: float,
    queue_summaries: Callable[[list[uuid.UUID]], None] | None = None,
) -> int:
    """Sync one folder. Returns how many older messages it copied (the backfill budget).
    New replies are summarized when `queue_summaries` is given."""

    def fetch(uids: list[int]) -> list[FetchedMessage]:
        return [m for m in client.fetch(uids) if m.received_at is None or m.received_at >= cutoff]

    status = client.examine(folder.name)
    if folder.uidvalidity != status.uidvalidity:
        # First sync, or the server renumbered the folder: copied mail can't be matched up.
        db.execute(delete(InboxMessage).where(InboxMessage.folder_id == folder.id))
        folder.uidvalidity = status.uidvalidity
        folder.uidnext = folder.backfill_below_uid = status.uidnext
        folder.highestmodseq = status.highestmodseq
        folder.reconciled_at = started
    else:
        start = folder.uidnext or 1
        if status.uidnext > start:  # new mail
            new = [uid for uid in client.search(f"UID {start}:* {since}") if uid >= start]
            for batch in _batches(new):
                if time.monotonic() > deadline:
                    break
                pending = _store(
                    db,
                    account,
                    folder,
                    fetch(batch),
                    started,
                    summarize=queue_summaries is not None,
                )
                folder.uidnext = batch[-1] + 1
                db.commit()
                if pending and queue_summaries is not None:
                    queue_summaries(pending)
            else:
                folder.uidnext = status.uidnext
        if (
            status.highestmodseq
            and folder.highestmodseq
            and status.highestmodseq > folder.highestmodseq
        ):
            _apply_flags(db, folder, client.flags("1:*", changed_since=folder.highestmodseq))
        if folder.reconciled_at is None or folder.reconciled_at <= started - FOLDER_INTERVAL:
            _reconcile(db, folder, client, since)
            folder.reconciled_at = started
        folder.highestmodseq = status.highestmodseq

    copied = 0
    below = folder.backfill_below_uid
    if below is not None and budget > 0:
        older = (
            [uid for uid in client.search(f"UID 1:{below - 1} {since}") if uid < below]
            if below > 1
            else []
        )
        take = older[-budget:]
        for batch in reversed(list(_batches(take))):  # newest first
            if time.monotonic() > deadline:
                break
            _store(db, account, folder, fetch(batch), started)
            copied += len(batch)
            folder.backfill_below_uid = batch[0]
            db.commit()
        else:
            if len(take) == len(older):
                folder.backfill_below_uid = None  # reached the history limit
    folder.last_synced_at = started
    return copied


def _reconcile(db: Session, folder: InboxFolder, client: MailboxClient, since: str) -> None:
    """Drop what was deleted on the server; without CONDSTORE, also refresh every flag."""
    on_server = set(client.search(since))
    local = set(db.scalars(select(InboxMessage.uid).where(InboxMessage.folder_id == folder.id)))
    for batch in _batches(sorted(local - on_server), 1000):
        db.execute(
            delete(InboxMessage).where(
                InboxMessage.folder_id == folder.id, InboxMessage.uid.in_(batch)
            )
        )
    if not client.condstore and local:
        _apply_flags(db, folder, client.flags(f"{min(local)}:*"))


def _flag_values(flags: frozenset[str]) -> tuple[bool, bool, bool, bool]:
    """Seen, flagged, answered and forwarded ($Forwarded: a keyword, which most servers keep)."""
    seen, flagged, answered = "\\seen" in flags, "\\flagged" in flags, "\\answered" in flags
    return seen, flagged, answered, "$forwarded" in flags


def _apply_flags(db: Session, folder: InboxFolder, flags: dict[int, frozenset[str]]) -> None:
    groups: dict[tuple[bool, bool, bool, bool], list[int]] = defaultdict(list)
    for uid, values in flags.items():
        groups[_flag_values(values)].append(uid)
    for (seen, flagged, answered, forwarded), uids in groups.items():
        for batch in _batches(uids, 1000):
            db.execute(
                update(InboxMessage)
                .where(
                    InboxMessage.folder_id == folder.id,
                    InboxMessage.uid.in_(batch),
                    or_(
                        InboxMessage.seen != seen,
                        InboxMessage.flagged != flagged,
                        InboxMessage.answered != answered,
                        InboxMessage.forwarded != forwarded,
                    ),
                )
                .values(seen=seen, flagged=flagged, answered=answered, forwarded=forwarded)
            )


def _is_reply(parsed: ParsedMessage, account: InboxAccount) -> bool:
    """An answer in an earlier thread, from someone other than the mailbox itself."""
    return bool(parsed.in_reply_to or parsed.references) and (
        (parsed.from_address or "").lower() != account.email_address
    )


def _store(
    db: Session,
    account: InboxAccount,
    folder: InboxFolder,
    messages: list[FetchedMessage],
    now: datetime,
    *,
    summarize: bool = False,
) -> list[uuid.UUID]:
    """Copy fetched messages. Returns the new replies marked for an AI summary."""
    rows = []
    for message in messages:
        parsed = parse_message(message.raw)
        seen, flagged, answered, forwarded = _flag_values(message.flags)
        rows.append(
            {
                "organization_id": account.organization_id,
                "account_id": account.id,
                "folder_id": folder.id,
                "uid": message.uid,
                "message_id": parsed.message_id,
                "in_reply_to": parsed.in_reply_to,
                "references_header": parsed.references,
                "thread_key": parsed.thread_key,
                "from_name": parsed.from_name,
                "from_address": parsed.from_address,
                "to_addresses": parsed.to,
                "cc_addresses": parsed.cc,
                "reply_to_addresses": parsed.reply_to,
                "subject": parsed.subject,
                "sent_at": parsed.sent_at,
                "received_at": message.received_at or parsed.sent_at or now,
                "seen": seen,
                "flagged": flagged,
                "answered": answered,
                "forwarded": forwarded,
                "size": message.size,
                "snippet": parsed.snippet,
                "body_text": parsed.body_text,
                "body_html": parsed.body_html,
                "attachments": parsed.attachments,
                "ai_status": (
                    AiStatus.PENDING if summarize and _is_reply(parsed, account) else None
                ),
            }
        )
    if not rows:
        return []
    inserted = db.execute(
        insert(InboxMessage)
        .values(rows)
        .on_conflict_do_nothing(index_elements=["folder_id", "uid"])
        .returning(InboxMessage.id, InboxMessage.ai_status)
    )
    return [message_id for message_id, status in inserted if status == AiStatus.PENDING]


FLAGS = {"seen": "\\Seen", "flagged": "\\Flagged"}  # message fields that can be changed
ANSWERED = "\\Answered"
FORWARDED = "$Forwarded"  # a keyword; a server that keeps none drops it
_SENT_ID = re.compile(r"<[\w.+-]+@[\w.-]+>")  # the Message-IDs make_msgid() writes


class FlagClient(Protocol):
    def select(self, name: str) -> FolderStatus: ...
    def store(self, uids: list[int], flag: str, on: bool) -> None: ...
    def close(self) -> None: ...


def push_flags(
    sessions: sessionmaker[Session],
    message_ids: list[uuid.UUID],
    fields: list[str],
    open_client: Callable[[InboxAccount], FlagClient],
) -> None:
    """Copy messages' current read or flagged marks (`fields`) to their mailboxes: one
    sign-in per mailbox, one change per folder and value.

    Sends the values the messages have now, so changes pushed out of order still end right.
    """
    with sessions() as db:
        rows = db.execute(
            select(InboxMessage, InboxFolder, InboxAccount)
            .join(InboxFolder, InboxFolder.id == InboxMessage.folder_id)
            .join(InboxAccount, InboxAccount.id == InboxMessage.account_id)
            .where(InboxMessage.id.in_(message_ids))  # any deleted since are left out
        ).all()
        grouped: dict[InboxAccount, dict[InboxFolder, list[InboxMessage]]] = defaultdict(
            lambda: defaultdict(list)
        )
        for message, folder, account in rows:
            grouped[account][folder].append(message)
        for account, folders in grouped.items():
            if account.status not in SYNCABLE:
                continue  # paused or signed out: the server's flags win at the next sync
            client = open_client(account)
            try:
                for folder, messages in folders.items():
                    if client.select(folder.name).uidvalidity != folder.uidvalidity:
                        continue  # renumbered: the UIDs may now name other messages
                    for name in fields:
                        for on in (True, False):
                            uids = [m.uid for m in messages if bool(getattr(m, name)) is on]
                            if uids:
                                client.store(uids, FLAGS[name], on)
            finally:
                client.close()


class SentClient(FlagClient, Protocol):
    def examine(self, name: str) -> FolderStatus: ...
    def search(self, criteria: str) -> list[int]: ...
    def append(self, name: str, raw: bytes) -> None: ...


def file_sent(
    sessions: sessionmaker[Session],
    account_id: uuid.UUID,
    message_id: str,
    raw: bytes,
    open_client: Callable[[InboxAccount], SentClient],
    *,
    original_id: uuid.UUID | None = None,
    mark: str | None = None,
) -> None:
    """Finish mail sent from the inbox: a copy in Sent, unless the server kept one when it
    sent it (Gmail's SMTP server, the Gmail API and Graph do), and `mark` (answered or
    forwarded) on the message it answers or forwards.

    Safe to run again: a copy already in Sent is found by its Message-ID.
    """
    if not _SENT_ID.fullmatch(message_id) or mark not in (None, ANSWERED, FORWARDED):
        raise ValueError("not a Message-ID, or not a mark")  # they go into IMAP commands
    with sessions() as db:
        account = db.get(InboxAccount, account_id)
        if account is None:
            return  # removed since
        original = None
        if original_id is not None and mark is not None:
            original = db.execute(  # None if deleted since
                select(InboxMessage, InboxFolder)
                .join(InboxFolder, InboxFolder.id == InboxMessage.folder_id)
                .where(InboxMessage.id == original_id, InboxMessage.account_id == account.id)
            ).first()
        sent = db.scalar(
            select(InboxFolder)
            .where(InboxFolder.account_id == account.id, InboxFolder.role == InboxFolderRole.SENT)
            .order_by(InboxFolder.name)
            .limit(1)
        )
        client = open_client(account)
        try:
            # The Gmail API and Graph always file what they send, under ids of their own.
            if sent is not None and account.provider == InboxProvider.IMAP:
                client.examine(sent.name)
                if not client.search(f'HEADER Message-ID "{message_id}"'):
                    client.append(sent.name, raw)
            if sent is not None:
                sent.last_synced_at = None  # copied into the inbox at the next sync
            if original is not None and mark is not None:
                message, folder = original
                if client.select(folder.name).uidvalidity == folder.uidvalidity:
                    client.store([message.uid], mark, True)
        finally:
            client.close()
        db.commit()
