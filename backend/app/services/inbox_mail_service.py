"""The master inbox's mail: folders, lists and search, reading, flags, mail actions
(delete, archive, junk, move), attachments, and mail written in the inbox (new mail,
replies, forwards) with its signatures and address suggestions.

Only members given access to a mailbox see its mail; anyone else gets 404, as for another
organization's data. Changing mail (a mark, a move) or sending it also needs INBOX_REPLY
(analysts and above): it acts on the mailbox itself, for everyone who uses it.
"""

import base64
import imaplib
import logging
import mimetypes
import re
import uuid
from collections import defaultdict
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol

from sqlalchemy import (
    ColumnElement,
    String,
    cast,
    column,
    delete,
    func,
    literal,
    or_,
    select,
    true,
    tuple_,
    union_all,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB, distinct_on, insert
from sqlalchemy.orm import Session, sessionmaker

from app.core.crypto import DecryptionError
from app.core.rate_limit import RateLimiter
from app.database.models import (
    InboxAccount,
    InboxAccountAccess,
    InboxFolder,
    InboxMessage,
    InboxScheduledMail,
    InboxSignature,
    User,
)
from app.database.models.enums import (
    AiLabel,
    InboxAccountStatus,
    InboxFolderRole,
    InboxProvider,
    ScheduledStatus,
)
from app.inbox import reply as reply_mail
from app.inbox.imap_client import (
    MAX_MESSAGE_BYTES,
    FetchedMessage,
    FolderStatus,
    ImapAuthError,
    ImapError,
    ImapFolderError,
    Moved,
)
from app.inbox.mime import find_attachment, html_to_text, sanitize_html
from app.inbox.smtp import SmtpAuthError, SmtpError, SmtpRefusedError, SmtpUnsureError
from app.inbox.sync import ANSWERED, FORWARDED, ROLE_ORDER, claim_due_accounts
from app.schemas.inbox import (
    MAX_RECIPIENTS,
    AddressIn,
    AddressOut,
    AttachmentOut,
    FolderOut,
    MailAction,
    MessageOut,
    MessagePage,
    MessageSummaryOut,
    RecipientsOut,
    ScheduledOut,
    SendOut,
    SendRequest,
    SignatureOut,
)
from app.services.audit import record_audit
from app.services.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitedError,
    ServiceError,
    UnavailableError,
    ValidationError,
)
from app.services.inbox_service import granted_accounts
from app.services.org_service import OrgContext, member_context
from app.services.permissions import Permission

logger = logging.getLogger(__name__)

# A download fetches the whole message again (attachments are not stored), up to this size.
DOWNLOAD_LIMIT = 50 * 1024 * 1024
MAX_SEARCH_TERMS = 8
# How alike a word must be to count as a typo, 0 to 1. Low, because swapped letters cost a lot:
# "invioce" scores 0.375 against "invoice".
TYPO_SIMILARITY = 0.35
TYPO_MIN_LENGTH = 4  # shorter words resemble too many others
SENDS_PER_HOUR = 60  # per mailbox
MAX_SCHEDULED = 50  # per member: each is kept whole, with its attachments
SCHEDULE_DAYS = 366  # how far ahead
# A send that takes longer than this was cut off (a worker crashed or was restarted).
SENDING_LIMIT = timedelta(minutes=15)
UNSURE = "It may have gone out. Look in Sent before you send it again."
ATTACHMENTS_LIMIT = 25 * 2**20  # in all, per message
# shortcut: Graph takes a request of 4 MB at most, and counts MIME base64-encoded, so
# Microsoft mailboxes attach 2 MB; more needs Mail.ReadWrite and upload sessions.
MICROSOFT_ATTACHMENTS_LIMIT = 2 * 2**20
CONTACTS_SHOWN = 8  # address suggestions
SYNCS_PER_MINUTE = 6  # per member: each one signs in to every mailbox they may read
ACTIONS_PER_MINUTE = 120  # moves and deletes, per member: each one signs in to mail servers
MARKS = {
    "read": ("seen", True),
    "unread": ("seen", False),
    "flag": ("flagged", True),
    "unflag": ("flagged", False),
}
DESTINATIONS = {  # the role of the folder an action moves mail to; "move" names its own
    "delete": InboxFolderRole.TRASH,
    "archive": InboxFolderRole.ARCHIVE,
    "junk": InboxFolderRole.JUNK,
    "not_junk": InboxFolderRole.INBOX,
}
TO_PREVIEW = 3  # To addresses in a list row
PARTICIPANTS_SHOWN = 5  # senders in a conversation's row
THREAD_SHOWN = 50  # a conversation's newest messages, in the reading pane
Sort = Literal["date", "from", "subject", "size", "relevance"]
SORTS: dict[str, Any] = {  # relevance depends on the search: see list_messages
    "date": InboxMessage.received_at,
    "from": func.lower(func.coalesce(InboxMessage.from_name, InboxMessage.from_address, "")),
    "subject": func.lower(func.coalesce(InboxMessage.subject, "")),
    "size": InboxMessage.size,
}
_TERM = re.compile(r"[\w@.+-]+")
SUMMARY = (  # a list row; select from InboxMessage joined to InboxAccount
    InboxMessage.id,
    InboxMessage.account_id,
    func.coalesce(InboxAccount.display_name, InboxAccount.email_address).label("mailbox"),
    InboxMessage.folder_id,
    InboxMessage.from_name,
    InboxMessage.from_address,
    InboxMessage.subject,
    InboxMessage.snippet,
    InboxMessage.received_at,
    InboxMessage.seen,
    InboxMessage.flagged,
    InboxMessage.answered,
    InboxMessage.forwarded,
    (func.jsonb_array_length(InboxMessage.attachments) > 0).label("has_attachments"),
    InboxMessage.ai_label,
    InboxMessage.size,
    InboxMessage.to_addresses,
    InboxMessage.thread_key,
)


class MessageSource(Protocol):
    def examine(self, name: str) -> FolderStatus: ...
    def fetch(self, uids: list[int], limit: int = MAX_MESSAGE_BYTES) -> list[FetchedMessage]: ...
    def close(self) -> None: ...


SourceOpener = Callable[[InboxAccount], MessageSource]


class MailClient(Protocol):
    """What mail actions need of a mailbox's server (app/inbox/imap_client.py)."""

    def select(self, name: str) -> FolderStatus: ...
    def move(self, uids: list[int], name: str) -> Moved | None: ...
    def delete_forever(self, uids: list[int]) -> None: ...
    def all_mail_folder(self) -> str | None: ...
    def close(self) -> None: ...


MailOpener = Callable[[InboxAccount], MailClient]
# Copies messages' changed marks to their mail server: one mailbox's messages per call.
FlagPush = Callable[[list[uuid.UUID], list[str]], None]
# Sends mail from the mailbox; returns the recipients its server refused.
MailSender = Callable[[InboxAccount, reply_mail.Mail], list[str]]
SyncQueue = Callable[[list[uuid.UUID]], None]  # starts the syncs of mailboxes just leased


@dataclass(frozen=True)
class Filing:
    """Mail that went out, to finish on its mail server: its copy in Sent, and the
    answered or forwarded mark on the message it answers or forwards."""

    account_id: uuid.UUID
    message_id: str  # the sent mail's own, to find a copy already in Sent
    raw: bytes  # the sent mail; empty when its provider files it (Gmail, Graph)
    original_id: uuid.UUID | None = None
    mark: str | None = None  # sync.ANSWERED or sync.FORWARDED


SentFiler = Callable[[Filing], None]
ScheduledQueue = Callable[[uuid.UUID], None]  # sends mail that is due


def queue_flag_push(message_ids: list[uuid.UUID], fields: list[str]) -> None:
    from app.workers.celery_app import MAILSYNC_QUEUE, PUSH_FLAGS_TASK_NAME, celery_app

    try:
        celery_app.send_task(
            PUSH_FLAGS_TASK_NAME,
            args=[[str(i) for i in message_ids], fields],
            queue=MAILSYNC_QUEUE,
        )
    except Exception:  # the change is saved here; the mail server just won't hear of it
        logger.warning("Could not queue a flag change for the mail server", exc_info=True)


def queue_filing(filing: Filing) -> None:
    from app.workers.celery_app import FILE_SENT_TASK_NAME, MAILSYNC_QUEUE, celery_app

    # shortcut: the message goes to the worker through Redis, up to 35 MB of it; fine at 60
    # sends an hour per mailbox, a temporary store for messages if that grows.
    try:
        celery_app.send_task(
            FILE_SENT_TASK_NAME,
            args=[
                str(filing.account_id),
                filing.message_id,
                base64.b64encode(filing.raw).decode(),
                str(filing.original_id) if filing.original_id else None,
                filing.mark,
            ],
            queue=MAILSYNC_QUEUE,
            countdown=5,  # a server that keeps its own copy has filed it by then
        )
    except Exception:  # the mail went out; only its copy in Sent is missing
        logger.warning("Could not queue filing sent mail in Sent", exc_info=True)


def queue_scheduled(scheduled_id: uuid.UUID) -> None:
    from app.workers.celery_app import MAILSYNC_QUEUE, SEND_SCHEDULED_TASK_NAME, celery_app

    try:
        celery_app.send_task(
            SEND_SCHEDULED_TASK_NAME, args=[str(scheduled_id)], queue=MAILSYNC_QUEUE
        )
    except Exception:  # beat finds it within the minute
        logger.warning("Could not queue scheduled mail", exc_info=True)


def queue_syncs(account_ids: list[uuid.UUID]) -> None:
    from app.workers.celery_app import MAILSYNC_QUEUE, SYNC_MAILBOX_TASK_NAME, celery_app

    for account_id in account_ids:
        try:
            celery_app.send_task(
                SYNC_MAILBOX_TASK_NAME, args=[str(account_id)], queue=MAILSYNC_QUEUE
            )
        except Exception:  # its lease runs out and beat syncs it then
            logger.warning("Could not queue a mailbox sync", exc_info=True)


def request_sync(db: Session, ctx: OrgContext, limiter: RateLimiter) -> list[uuid.UUID]:
    """Lease every mailbox the member may read for a sync now, not within the minute."""
    limiter.hit("inbox-sync", str(ctx.user.id), limit=SYNCS_PER_MINUTE, window_seconds=60)
    return claim_due_accounts(db, only=granted_accounts(db, ctx))


def _search_terms(text: str) -> list[str]:
    terms = [t for t in (w.strip("@.+-_") for w in _TERM.findall(text.lower())) if t]
    return terms[:MAX_SEARCH_TERMS]


def search_query(text: str) -> str | None:
    """Every word typed as a prefix (to_tsquery syntax), so "inv" finds "invoice"."""
    return " & ".join(f"'{t}':*" for t in _search_terms(text)) or None


def _matches(query: str) -> ColumnElement[bool]:
    return InboxMessage.search.op("@@", is_comparison=True)(func.to_tsquery("simple", query))


def _typo_filters(text: str) -> list[ColumnElement[bool]]:
    """Each word as typed, or one like it in the subject or sender. Empty if no word can be a
    typo: numbers and addresses must match, or invoice 4521 would find 4522."""
    terms = _search_terms(text)
    typos = {t for t in terms if t.isalpha() and len(t) >= TYPO_MIN_LENGTH}
    if not typos:
        return []
    return [
        or_(
            _matches(f"'{t}':*"),
            literal(t).op("<%", is_comparison=True)(InboxMessage.search_fuzzy),
        )
        if t in typos
        else _matches(f"'{t}':*")
        for t in terms
    ]


def list_folders(db: Session, ctx: OrgContext) -> list[FolderOut]:
    granted = granted_accounts(db, ctx)
    counts = (
        select(
            InboxMessage.folder_id,
            func.count().label("total"),
            func.count().filter(InboxMessage.seen.is_(False)).label("unread"),
        )
        .where(
            InboxMessage.organization_id == ctx.organization.id,
            InboxMessage.account_id.in_(granted),
        )
        .group_by(InboxMessage.folder_id)
        .subquery()
    )
    rows = db.execute(
        select(
            InboxFolder,
            InboxAccount.email_address,
            func.coalesce(counts.c.unread, 0),
            func.coalesce(counts.c.total, 0),
        )
        .join(InboxAccount, InboxAccount.id == InboxFolder.account_id)
        .outerjoin(counts, counts.c.folder_id == InboxFolder.id)
        .where(
            InboxFolder.organization_id == ctx.organization.id,
            InboxFolder.account_id.in_(granted),
        )
    ).all()
    rows = sorted(rows, key=lambda r: (r[1], ROLE_ORDER[r[0].role], r[0].display_name.lower()))
    return [
        FolderOut(
            id=f.id, account_id=f.account_id, name=f.display_name, role=f.role, unread=n, total=t
        )
        for f, _, n, t in rows
    ]


def _cursor(value: str | None, sort: str) -> tuple[datetime, uuid.UUID] | int:
    """Where the next items start: after a (received_at, id) by date, else an offset."""
    if not value:
        return 0
    try:
        if sort == "date" and "|" in value:
            moment, _, ident = value.partition("|")
            when = datetime.fromisoformat(moment)
            if when.tzinfo is None:
                raise ValueError("no time zone")
            return when, uuid.UUID(ident)
        return max(0, int(value))
    except ValueError as exc:
        raise ValidationError("The list changed since it was loaded. Reload it.") from exc


def list_messages(
    db: Session,
    ctx: OrgContext,
    *,
    folder_id: uuid.UUID | None = None,
    everywhere: bool = False,
    q: str | None = None,
    unread: bool = False,
    flagged: bool = False,
    has_attachments: bool = False,
    label: AiLabel | None = None,
    sort: Sort = "date",
    ascending: bool = False,
    cursor: str | None = None,
    page_size: int = 50,
    conversations: bool = False,
) -> MessagePage:
    """One folder; every Inbox; or, `everywhere`, every folder the user may read.

    By date, `cursor` continues after the last message shown, so mail arriving or leaving in
    the meantime never shifts what comes next. Other orders continue from an offset.

    With `conversations`, each conversation's messages in a folder show as its newest, read
    once all are, with the count and senders of the whole conversation in the mailbox.

    A search that finds nothing is tried again allowing for typos. By relevance, the best
    match comes first; without a search, that is by date.
    """
    granted = granted_accounts(db, ctx)
    filters = [
        InboxMessage.organization_id == ctx.organization.id,
        InboxMessage.account_id.in_(granted),
    ]
    if folder_id is not None:
        if not db.scalar(
            select(InboxFolder.id).where(
                InboxFolder.id == folder_id,
                InboxFolder.organization_id == ctx.organization.id,
                InboxFolder.account_id.in_(granted),
            )
        ):
            raise NotFoundError("Folder not found.")
        filters.append(InboxMessage.folder_id == folder_id)
    elif not everywhere:
        filters.append(
            InboxMessage.folder_id.in_(
                select(InboxFolder.id).where(
                    InboxFolder.organization_id == ctx.organization.id,
                    InboxFolder.role == InboxFolderRole.INBOX,
                )
            )
        )
    if unread:
        filters.append(InboxMessage.seen.is_(False))
    if flagged:
        filters.append(InboxMessage.flagged.is_(True))
    if has_attachments:
        filters.append(func.jsonb_array_length(InboxMessage.attachments) > 0)
    if label is not None:
        filters.append(InboxMessage.ai_label == label)
    query = search_query(q) if q else None
    if sort == "relevance" and not query:
        sort = "date"

    def count(*where: ColumnElement[bool]) -> int:
        return db.scalar(select(func.count()).select_from(InboxMessage).where(*where)) or 0

    if q and query:
        exact = [*filters, _matches(query)]
        relevance: Any = func.ts_rank(InboxMessage.search, func.to_tsquery("simple", query))
        total = count(*exact)
        if total == 0 and (typos := _typo_filters(q)):
            # What <% compares with, for this transaction only
            db.execute(
                select(
                    func.set_config(
                        "pg_trgm.word_similarity_threshold", str(TYPO_SIMILARITY), true()
                    )
                )
            )
            filters += typos
            relevance = func.word_similarity(q, InboxMessage.search_fuzzy)
            total = count(*filters)
        else:
            filters = exact
    else:
        total = count(*filters)
    after = _cursor(cursor, sort)
    key = relevance if sort == "relevance" else SORTS[sort]
    order = [key.asc() if ascending else key.desc()]
    if sort != "date":
        order.append(InboxMessage.received_at.desc())
    order.append(InboxMessage.id.asc() if ascending and sort == "date" else InboxMessage.id.desc())
    stmt = (
        select(*SUMMARY)
        .join(InboxAccount, InboxAccount.id == InboxMessage.account_id)
        .where(*filters)
    )
    if conversations:
        # shortcut: ranks all the view's mail for each page; keep a table of conversations
        # if folders grow past ~100k messages.
        conversation = (
            InboxMessage.folder_id,
            func.coalesce(InboxMessage.thread_key, cast(InboxMessage.id, String)),
        )
        newest = (
            select(
                InboxMessage.id,
                func.row_number()
                .over(
                    partition_by=conversation,
                    order_by=(InboxMessage.received_at.desc(), InboxMessage.id.desc()),
                )
                .label("rank"),
                func.bool_and(InboxMessage.seen).over(partition_by=conversation).label("all_seen"),
            )
            .where(*filters)
            .subquery()
        )
        stmt = (
            stmt.join(newest, newest.c.id == InboxMessage.id)
            .where(newest.c.rank == 1)
            .add_columns(newest.c.all_seen)
        )
    offset = 0
    if isinstance(after, tuple):
        position = tuple_(InboxMessage.received_at, InboxMessage.id)
        stmt = stmt.where(position > tuple_(*after) if ascending else position < tuple_(*after))
    else:
        offset = after
    rows = db.execute(stmt.order_by(*order).limit(page_size + 1).offset(offset)).all()
    more, rows = len(rows) > page_size, rows[:page_size]
    next_cursor = None
    if more:
        last = rows[-1]
        next_cursor = (
            f"{last.received_at.isoformat()}|{last.id}"
            if sort == "date"
            else str(offset + page_size)
        )
    if conversations:
        threads = _conversations(db, ctx, rows)
        items = [
            _summary(
                row,
                seen=row.all_seen,
                **_thread_fields(threads.get((row.account_id, row.thread_key)) or [row]),
            )
            for row in rows
        ]
    else:
        items = [_summary(row) for row in rows]
    return MessagePage(items=items, total=total, next_cursor=next_cursor)


def _summary(row: Any, **changes: Any) -> MessageSummaryOut:
    """A list row from SUMMARY's columns."""
    return MessageSummaryOut.model_validate(
        dict(row._mapping)
        | {"to_preview": row.to_addresses[:TO_PREVIEW], "to_count": len(row.to_addresses)}
        | changes
    )


def _conversations(
    db: Session, ctx: OrgContext, rows: Sequence[Any]
) -> dict[tuple[uuid.UUID, str], list[Any]]:
    """The senders of these rows' conversations, in every folder of their mailboxes."""
    keys = {(row.account_id, row.thread_key) for row in rows if row.thread_key}
    found: dict[tuple[uuid.UUID, str], list[Any]] = defaultdict(list)
    if keys:
        for member in db.execute(
            select(
                InboxMessage.account_id,
                InboxMessage.thread_key,
                InboxMessage.from_name,
                InboxMessage.from_address,
            )
            .where(
                InboxMessage.organization_id == ctx.organization.id,
                tuple_(InboxMessage.account_id, InboxMessage.thread_key).in_(keys),
            )
            .order_by(InboxMessage.received_at, InboxMessage.id)
        ):
            found[(member.account_id, member.thread_key)].append(member)
    return found


def _thread_fields(members: Sequence[Any]) -> dict[str, Any]:
    """A conversation row's count, and who wrote its messages, first to last, each once."""
    people: dict[str, AddressOut] = {}
    for member in members:
        if member.from_address and len(people) < PARTICIPANTS_SHOWN:
            people.setdefault(
                member.from_address.lower(),
                AddressOut(name=member.from_name, address=member.from_address),
            )
    return {"thread_count": len(members), "participants": list(people.values())}


def get_thread(db: Session, ctx: OrgContext, message_id: uuid.UUID) -> list[MessageSummaryOut]:
    """A message's conversation in its mailbox, from every folder (Sent too), newest first."""
    message, _, account = _readable(db, ctx, message_id)
    same = (
        InboxMessage.thread_key == message.thread_key
        if message.thread_key is not None
        else InboxMessage.id == message.id
    )
    rows = db.execute(
        select(*SUMMARY)
        .join(InboxAccount, InboxAccount.id == InboxMessage.account_id)
        .where(InboxMessage.account_id == account.id, same)
        .order_by(InboxMessage.received_at.desc(), InboxMessage.id.desc())
        .limit(THREAD_SHOWN)
    ).all()
    return [_summary(row) for row in rows]


def _readable(
    db: Session, ctx: OrgContext, message_id: uuid.UUID
) -> tuple[InboxMessage, InboxFolder, InboxAccount]:
    row = db.execute(
        select(InboxMessage, InboxFolder, InboxAccount)
        .join(InboxFolder, InboxFolder.id == InboxMessage.folder_id)
        .join(InboxAccount, InboxAccount.id == InboxMessage.account_id)
        .where(
            InboxMessage.id == message_id,
            InboxMessage.organization_id == ctx.organization.id,
            InboxMessage.account_id.in_(granted_accounts(db, ctx)),
        )
    ).first()
    if row is None:
        raise NotFoundError("Message not found.")
    message, folder, account = row
    return message, folder, account


def _recipients(message: InboxMessage, account: InboxAccount, reply_all: bool) -> RecipientsOut:
    to, cc = reply_mail.recipients(message, account.email_address, reply_all=reply_all)
    return RecipientsOut(
        to=[AddressOut.model_validate(c) for c in to], cc=[AddressOut.model_validate(c) for c in cc]
    )


def _out(message: InboxMessage, folder: InboxFolder, account: InboxAccount) -> MessageOut:
    return MessageOut(
        id=message.id,
        account_id=account.id,
        mailbox=account.display_name or account.email_address,
        folder_id=folder.id,
        folder=folder.display_name,
        from_name=message.from_name,
        from_address=message.from_address,
        subject=message.subject,
        snippet=message.snippet,
        received_at=message.received_at,
        seen=message.seen,
        flagged=message.flagged,
        answered=message.answered,
        forwarded=message.forwarded,
        has_attachments=bool(message.attachments),
        size=message.size,
        to_preview=[AddressOut.model_validate(a) for a in message.to_addresses[:TO_PREVIEW]],
        to_count=len(message.to_addresses),
        to=[AddressOut.model_validate(a) for a in message.to_addresses],
        cc=[AddressOut.model_validate(a) for a in message.cc_addresses],
        reply_to=[AddressOut.model_validate(a) for a in message.reply_to_addresses],
        sent_at=message.sent_at,
        body_text=message.body_text,
        body_html=message.body_html,
        attachments=[AttachmentOut.model_validate(a) for a in message.attachments],
        reply_recipients=_recipients(message, account, reply_all=False),
        reply_all_recipients=_recipients(message, account, reply_all=True),
        ai_label=message.ai_label,
        ai_status=message.ai_status,
        ai_summary=message.ai_summary,
    )


def get_message(db: Session, ctx: OrgContext, message_id: uuid.UUID) -> MessageOut:
    return _out(*_readable(db, ctx, message_id))


def update_message(
    db: Session,
    ctx: OrgContext,
    message_id: uuid.UUID,
    *,
    seen: bool | None = None,
    flagged: bool | None = None,
) -> tuple[MessageOut, list[str]]:
    """Mark read or flagged here at once. Returns the fields that changed, for the server."""
    message, folder, account = _readable(db, ctx, message_id)
    ctx.require(Permission.INBOX_REPLY)
    changed = []
    for name, value in (("seen", seen), ("flagged", flagged)):
        if value is not None and getattr(message, name) != value:
            setattr(message, name, value)
            changed.append(name)
    db.flush()
    return _out(message, folder, account), changed


Pushes = list[tuple[list[uuid.UUID], list[str]]]  # FlagPush's calls still to make


def apply_action(
    db: Session,
    ctx: OrgContext,
    ids: list[uuid.UUID],
    action: MailAction,
    *,
    folder_id: uuid.UUID | None = None,
    open_client: MailOpener,
    limiter: RateLimiter,
    whole_threads: bool = False,
) -> tuple[int, Pushes]:
    """Do what Outlook's buttons do to these messages (`whole_threads`: and to the rest of
    each one's conversation in its folder, as a conversation's row). Returns how many changed.

    Read and flagged marks change here at once and are returned to push (FlagPush), one
    mailbox each. Moves and deletes happen on the mail server first, one folder at a time;
    each folder's change is saved here as soon as its server made it, so when a later one
    fails, the error is raised and what was done stays done.
    """
    chosen: ColumnElement[bool] = InboxMessage.id.in_(ids)
    if whole_threads:
        threads = select(InboxMessage.folder_id, InboxMessage.thread_key).where(
            chosen,
            InboxMessage.organization_id == ctx.organization.id,
            InboxMessage.thread_key.is_not(None),
        )
        chosen = or_(chosen, tuple_(InboxMessage.folder_id, InboxMessage.thread_key).in_(threads))
    rows = db.execute(
        select(InboxMessage, InboxFolder)
        .join(InboxFolder, InboxFolder.id == InboxMessage.folder_id)
        .where(
            chosen,
            InboxMessage.organization_id == ctx.organization.id,
            InboxMessage.account_id.in_(granted_accounts(db, ctx)),
        )
        .order_by(InboxFolder.name, InboxMessage.uid)  # each folder in turn, in a known order
    ).all()
    if not set(ids) <= {message.id for message, _ in rows}:
        raise NotFoundError("Message not found.")
    ctx.require(Permission.INBOX_REPLY)
    if action in MARKS:
        name, value = MARKS[action]
        marked: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
        for message, _ in rows:
            if getattr(message, name) != value:
                setattr(message, name, value)
                marked[message.account_id].append(message.id)
        db.flush()
        return sum(map(len, marked.values())), [(group, [name]) for group in marked.values()]

    limiter.hit("inbox-action", str(ctx.user.id), limit=ACTIONS_PER_MINUTE, window_seconds=60)
    groups: dict[uuid.UUID, dict[InboxFolder, list[InboxMessage]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for message, folder in rows:
        groups[message.account_id][folder].append(message)
    accounts = list(
        db.scalars(
            select(InboxAccount)
            .where(InboxAccount.id.in_(groups))
            .order_by(InboxAccount.email_address)
        )
    )
    targets = {account.id: _target(db, account, action, folder_id) for account in accounts}
    changed = 0
    for account in accounts:
        with _mail_server(account):
            client = open_client(account)
            try:
                target = targets[account.id]
                into = target.name if target else None
                if action == "archive" and into is None:
                    into = client.all_mail_folder()  # Gmail: archived mail leaves the Inbox
                    if into is None:
                        raise ValidationError(f"{account.email_address} has no Archive folder.")
                role = DESTINATIONS.get(action)
                # Mail put in Trash, by Delete or by moving it there, is audited as deleted.
                deleting = action == "delete_forever" or (
                    target is not None and target.role == InboxFolderRole.TRASH
                )
                for folder, messages in groups[account.id].items():
                    if folder.role == role or (target is not None and folder.id == target.id):
                        continue  # already there
                    if client.select(folder.name).uidvalidity != folder.uidvalidity:
                        raise ConflictError(
                            "This folder changed on the mail server. Try again in a minute."
                        )
                    uids = [m.uid for m in messages]
                    if into is None:  # delete_forever
                        client.delete_forever(uids)
                        for message in messages:
                            db.delete(message)
                    else:
                        _relocate(db, messages, target, client.move(uids, into))
                    if deleting:
                        record_audit(
                            db,
                            action="inbox.mail_deleted",
                            organization_id=ctx.organization.id,
                            actor_user_id=ctx.user.id,
                            target_type="inbox_account",
                            target_id=account.id,
                            details={
                                "email_address": account.email_address,
                                "folder": folder.display_name,
                                "count": len(messages),
                                "forever": action == "delete_forever",
                            },
                        )
                    db.commit()  # the mail server has done it: keep our copy in step
                    changed += len(messages)
            finally:
                client.close()
    return changed, []


def _target(
    db: Session, account: InboxAccount, action: MailAction, folder_id: uuid.UUID | None
) -> InboxFolder | None:
    """The folder an action moves this mailbox's mail to. None: delete it forever, or (for
    archive) Gmail's All Mail, which isn't copied. Checked before anything is changed."""
    if account.status == InboxAccountStatus.PAUSED:
        raise ValidationError(f"{account.email_address} is paused. Resume it to change its mail.")
    if account.status == InboxAccountStatus.AUTH_FAILED:
        raise ValidationError(
            f"{account.email_address} can't sign in, so its mail can't be changed. "
            "Reconnect the mailbox."
        )
    if action == "delete_forever":
        return None
    if action == "move":
        target = db.get(InboxFolder, folder_id) if folder_id else None
        if target is None or target.account_id != account.id:
            raise ValidationError("Mail can only be moved to a folder of its own mailbox.")
        return target
    role = DESTINATIONS[action]
    target = db.scalar(
        select(InboxFolder)
        .where(InboxFolder.account_id == account.id, InboxFolder.role == role)
        .order_by(InboxFolder.name)
        .limit(1)
    )
    if target is None and not (action == "archive" and account.provider == InboxProvider.GOOGLE):
        hint = " Delete the mail forever instead." if action == "delete" else ""
        raise ValidationError(f"{account.email_address} has no {role.title()} folder.{hint}")
    return target


def _relocate(
    db: Session, messages: list[InboxMessage], target: InboxFolder | None, moved: Moved | None
) -> None:
    """Our copy of moved mail: in its new folder, under the UIDs the server gave it there.
    Without them, it is left out and the folder copied again at the next sync."""
    if target is None or moved is None or moved.uidvalidity != target.uidvalidity:
        for message in messages:
            db.delete(message)
        if target is not None:
            target.last_synced_at = None
        return
    taken = set(  # a sync may have copied some there already
        db.scalars(
            select(InboxMessage.uid).where(
                InboxMessage.folder_id == target.id, InboxMessage.uid.in_(moved.uids.values())
            )
        )
    )
    for message in messages:
        uid = moved.uids.get(message.uid)
        if uid is None or uid in taken:
            db.delete(message)
            if uid is None:
                target.last_synced_at = None
        else:
            message.folder_id, message.uid = target.id, uid


@contextmanager
def _mail_server(account: InboxAccount) -> Iterator[None]:
    """A mail server's failures as errors to show."""
    address, host = account.email_address, account.imap_host
    try:
        yield
    except (ImapAuthError, DecryptionError) as exc:
        raise ValidationError(f"{address} can't sign in. Reconnect the mailbox.") from exc
    except ImapFolderError as exc:
        raise NotFoundError("This folder is no longer in the mailbox.") from exc
    except ImapError as exc:
        raise UnavailableError(str(exc)) from exc
    except (imaplib.IMAP4.error, OSError) as exc:
        raise UnavailableError(f"Lost the connection to {host}. Try again.") from exc


def _sender_name(db: Session, account: InboxAccount) -> str | None:
    """The name this mailbox's own mail goes out under: from its newest message in Sent, else
    the name it was given here."""
    return (
        db.scalar(
            select(InboxMessage.from_name)
            .join(InboxFolder, InboxFolder.id == InboxMessage.folder_id)
            .where(
                InboxMessage.account_id == account.id,
                InboxFolder.role == InboxFolderRole.SENT,
                func.lower(InboxMessage.from_address) == account.email_address.lower(),
                InboxMessage.from_name.is_not(None),
            )
            .order_by(InboxMessage.received_at.desc())
            .limit(1)
        )
        or account.display_name
    )


def _can_send(account: InboxAccount) -> None:
    if account.provider == InboxProvider.IMAP and not (account.smtp_host and account.smtp_port):
        raise ValidationError(
            f"{account.email_address} was connected without an SMTP server, so it can only "
            "read mail. Reconnect it with its SMTP server to send mail."
        )
    if account.status == InboxAccountStatus.AUTH_FAILED:
        raise ValidationError(
            f"{account.email_address} can't sign in, so it can't send. Reconnect the mailbox."
        )


def _granted_account(db: Session, ctx: OrgContext, account_id: uuid.UUID | None) -> InboxAccount:
    account = db.scalar(
        select(InboxAccount).where(
            InboxAccount.id == account_id,
            InboxAccount.organization_id == ctx.organization.id,
            InboxAccount.id.in_(granted_accounts(db, ctx)),
        )
    )
    if account is None:
        raise NotFoundError("Mailbox not found.")
    return account


def _addresses(contacts: list[AddressIn]) -> list[reply_mail.Contact]:
    """What the member typed, every one checked: the mail goes to all of them or to none."""
    found: list[reply_mail.Contact] = []
    for contact in contacts:
        value: reply_mail.Contact = {"name": contact.name, "address": contact.address.strip()}
        if not reply_mail.is_address(value):
            raise ValidationError(f'"{contact.address}" isn\'t an email address mail can go to.')
        found.append(value)
    return found


def attachments_limit(account: InboxAccount) -> int:
    if account.provider == InboxProvider.MICROSOFT:
        return MICROSOFT_ATTACHMENTS_LIMIT
    return ATTACHMENTS_LIMIT


def too_large(limit: int) -> ValidationError:
    return ValidationError(f"Attachments can be {limit // 2**20} MB in all from this mailbox.")


def _fetch(
    account: InboxAccount,
    folder: InboxFolder,
    message: InboxMessage,
    open_source: SourceOpener,
    done: str,
) -> bytes:
    """The message as its mail server has it now; attachments are not stored here. `done`:
    what is being done with its attachments, for the errors ("downloaded")."""
    if message.size > DOWNLOAD_LIMIT:
        raise ValidationError(
            f"This message is too large for its attachments to be {done} here. Use your mail app."
        )
    try:
        source = open_source(account)
    except (ImapAuthError, DecryptionError) as exc:
        raise ValidationError(
            f"{account.email_address} can't sign in, so its attachments can't be {done}. "
            "Reconnect the mailbox."
        ) from exc
    except (ImapError, imaplib.IMAP4.error, OSError) as exc:
        raise UnavailableError(f"Couldn't reach {account.imap_host}. Try again later.") from exc
    try:
        if source.examine(folder.name).uidvalidity != folder.uidvalidity:
            raise ConflictError("This folder changed on the mail server. Try again in a minute.")
        fetched = source.fetch([message.uid], limit=DOWNLOAD_LIMIT)
    except ImapFolderError as exc:
        raise NotFoundError("This folder is no longer in the mailbox.") from exc
    except (ImapError, imaplib.IMAP4.error, OSError) as exc:
        raise UnavailableError(f"Couldn't reach {account.imap_host}. Try again later.") from exc
    finally:
        source.close()
    if not fetched:
        raise NotFoundError("This message is no longer in the mailbox.")
    return fetched[0].raw


def _attachment(raw: bytes, listed: dict[str, Any]) -> reply_mail.Attachment:
    found = find_attachment(raw, listed["part"])
    if found is None:
        raise NotFoundError("This attachment is no longer in the mailbox.")
    data, filename, content_type = found
    name = filename or listed.get("filename")
    extension = mimetypes.guess_extension(content_type) or ""
    return reply_mail.Attachment(name or f"attachment{extension}", content_type, data)


@dataclass(frozen=True)
class Prepared:
    """Checked mail, ready to go out."""

    account: InboxAccount
    mail: reply_mail.Mail
    original: InboxMessage | None
    details: dict[str, Any]  # for the audit log


def _prepare(
    db: Session,
    ctx: OrgContext,
    draft: SendRequest,
    uploads: list[reply_mail.Attachment],
    *,
    open_source: SourceOpener,
    limiter: RateLimiter,
    scope: str,
    now: datetime,
) -> Prepared:
    """Mail written in the inbox: new mail from a mailbox the member may read, or a reply or
    forward from its message's mailbox. A forward can take the original's attachments, read
    from its mail server."""
    original: InboxMessage | None = None
    folder: InboxFolder | None = None
    if draft.message_id is not None:
        original, folder, account = _readable(db, ctx, draft.message_id)
    else:
        account = _granted_account(db, ctx, draft.account_id)
    ctx.require(Permission.INBOX_REPLY)
    _can_send(account)
    to, cc, bcc = _addresses(draft.to), _addresses(draft.cc), _addresses(draft.bcc)
    if not to + cc + bcc:
        raise ValidationError("Add someone to send it to.")
    if len(to + cc + bcc) > MAX_RECIPIENTS:
        raise ValidationError(f"Mail can go to {MAX_RECIPIENTS} people at most.")
    forward = draft.mode == "forward"
    listed = {a.get("part"): a for a in original.attachments} if original else {}
    parts = list(dict.fromkeys(draft.forward_parts))
    if parts and not (forward and all(part in listed for part in parts)):
        raise NotFoundError("Attachment not found.")
    if not (forward or uploads or html_to_text(draft.html)):
        raise ValidationError("Write your message first.")
    limit = attachments_limit(account)
    if sum(len(a.data) for a in uploads) > limit:
        raise too_large(limit)
    limiter.hit(scope, str(account.id), limit=SENDS_PER_HOUR, window_seconds=3600)
    attachments = list(uploads)
    if parts and original is not None and folder is not None:
        raw = _fetch(account, folder, original, open_source, "forwarded")
        attachments += [_attachment(raw, listed[part]) for part in parts]
    size = sum(len(a.data) for a in attachments)
    if size > limit:
        raise too_large(limit)
    mail = reply_mail.build_mail(
        own_address=account.email_address,
        own_name=_sender_name(db, account),
        to=to,
        cc=cc,
        bcc=bcc,
        subject=draft.subject,
        html=draft.html,
        now=now,
        original=original,
        forward=forward,
        attachments=attachments,
    )
    details = {
        "email_address": account.email_address,
        "mode": draft.mode,
        "recipients": mail.recipients,
        "attachments": len(attachments),
        "attachment_bytes": size,
    }
    return Prepared(account, mail, original, details)


def _deliver(
    db: Session, ctx: OrgContext, prepared: Prepared, send: MailSender
) -> tuple[SendOut, Filing]:
    """Send it, and mark the message it answers or forwards. Returns what to file in Sent
    (SentFiler) once this is committed."""
    account, mail, original = prepared.account, prepared.mail, prepared.original
    try:
        refused = send(account, mail)
    except SmtpAuthError as exc:
        raise ValidationError(f"{exc} Reconnect the mailbox.") from exc
    except DecryptionError as exc:
        raise ValidationError(
            f"{account.email_address} can't sign in to send mail. Reconnect the mailbox."
        ) from exc
    except SmtpRefusedError as exc:
        raise ValidationError(str(exc)) from exc
    except SmtpUnsureError as exc:
        raise UnavailableError(f"{exc} {UNSURE}") from exc
    except SmtpError as exc:
        raise UnavailableError(f"{exc} Your message wasn't sent; try again.") from exc
    except ValidationError as exc:  # the SSRF guard: the SMTP server's name no longer checks out
        raise ValidationError(f"{exc} Your message wasn't sent.") from exc
    mark = None
    if original is not None:
        forward = prepared.details["mode"] == "forward"
        mark = FORWARDED if forward else ANSWERED
        if forward:
            original.forwarded = True
        else:
            original.answered = True
    record_audit(
        db,
        action="inbox.mail_sent",
        organization_id=ctx.organization.id,
        actor_user_id=ctx.user.id,
        target_type="inbox_account",
        target_id=account.id,
        details=prepared.details,
    )
    db.flush()
    return SendOut(refused=refused), Filing(
        account.id,
        mail.message_id,
        mail.raw if account.provider == InboxProvider.IMAP else b"",
        original.id if original is not None else None,
        mark,
    )


def send_mail(
    db: Session,
    ctx: OrgContext,
    draft: SendRequest,
    uploads: list[reply_mail.Attachment],
    *,
    send: MailSender,
    open_source: SourceOpener,
    limiter: RateLimiter,
) -> tuple[SendOut, Filing]:
    """Send mail written in the inbox. Returns what to file in Sent once this is committed."""
    prepared = _prepare(
        db,
        ctx,
        draft,
        uploads,
        open_source=open_source,
        limiter=limiter,
        scope="inbox-send",
        now=datetime.now(UTC),
    )
    return _deliver(db, ctx, prepared, send)


def _check_time(send_at: datetime, now: datetime) -> None:
    if send_at <= now:
        raise ValidationError("Choose a time that hasn't passed.")
    if send_at > now + timedelta(days=SCHEDULE_DAYS):
        raise ValidationError("Mail can be scheduled up to a year ahead.")


def schedule_mail(
    db: Session,
    ctx: OrgContext,
    draft: SendRequest,
    uploads: list[reply_mail.Attachment],
    send_at: datetime,
    *,
    open_source: SourceOpener,
    limiter: RateLimiter,
) -> ScheduledOut:
    """Keep mail written in the inbox to send at `send_at`. It is checked and finished now, so
    what it quotes and forwards is there even if the original is deleted meanwhile."""
    now = datetime.now(UTC)
    _check_time(send_at, now)
    kept = db.scalar(
        select(func.count()).where(
            InboxScheduledMail.organization_id == ctx.organization.id,
            InboxScheduledMail.user_id == ctx.user.id,
        )
    )
    if (kept or 0) >= MAX_SCHEDULED:
        raise ValidationError(f"You can have {MAX_SCHEDULED} scheduled emails at most.")
    prepared = _prepare(
        db,
        ctx,
        draft,
        uploads,
        open_source=open_source,
        limiter=limiter,
        scope="inbox-schedule",
        now=now,
    )
    row = InboxScheduledMail(
        organization_id=ctx.organization.id,
        account_id=prepared.account.id,
        user_id=ctx.user.id,
        send_at=send_at,
        subject=draft.subject,
        body_text=html_to_text(draft.html),
        details=prepared.details,
        message_id=prepared.mail.message_id,
        original_id=prepared.original.id if prepared.original else None,
        raw=prepared.mail.raw,
    )
    db.add(row)
    db.flush()
    return _scheduled_out(row, prepared.account, now)


def _scheduled_out(row: InboxScheduledMail, account: InboxAccount, now: datetime) -> ScheduledOut:
    due = row.status == ScheduledStatus.WAITING and row.send_at <= now
    return ScheduledOut(
        id=row.id,
        mailbox=account.display_name or account.email_address,
        recipients=row.details["recipients"],
        subject=row.subject,
        body_text=row.body_text,
        attachments=row.details["attachments"],
        send_at=row.send_at,
        status=ScheduledStatus.SENDING if due else row.status,
        error=row.error,
    )


def list_scheduled(db: Session, ctx: OrgContext) -> list[ScheduledOut]:
    """The member's own mail to send later, and what couldn't be sent: the next one first."""
    rows = db.execute(
        select(InboxScheduledMail, InboxAccount)
        .join(InboxAccount, InboxAccount.id == InboxScheduledMail.account_id)
        .where(
            InboxScheduledMail.organization_id == ctx.organization.id,
            InboxScheduledMail.user_id == ctx.user.id,
        )
        .order_by(InboxScheduledMail.send_at, InboxScheduledMail.id)
    )
    now = datetime.now(UTC)
    return [_scheduled_out(row, account, now) for row, account in rows]


def _own_scheduled(db: Session, ctx: OrgContext, scheduled_id: uuid.UUID) -> InboxScheduledMail:
    """Locked, so no worker takes it meanwhile."""
    row = db.scalar(
        select(InboxScheduledMail)
        .where(
            InboxScheduledMail.id == scheduled_id,
            InboxScheduledMail.organization_id == ctx.organization.id,
            InboxScheduledMail.user_id == ctx.user.id,
        )
        .with_for_update()
    )
    if row is None:
        raise NotFoundError("This email was already sent or cancelled.")
    if row.status == ScheduledStatus.SENDING:
        raise ConflictError("This email is being sent now.")
    return row


def reschedule(
    db: Session, ctx: OrgContext, scheduled_id: uuid.UUID, send_at: datetime | None
) -> None:
    """Send it at another time, or now (None): also mail that couldn't be sent."""
    row = _own_scheduled(db, ctx, scheduled_id)
    ctx.require(Permission.INBOX_REPLY)
    if row.status == ScheduledStatus.PARTLY:
        raise ConflictError("This email was already sent.")
    now = datetime.now(UTC)
    if send_at is not None:
        _check_time(send_at, now)
    row.send_at = send_at or now
    row.status, row.error = ScheduledStatus.WAITING, None
    db.flush()


def cancel_scheduled(db: Session, ctx: OrgContext, scheduled_id: uuid.UUID) -> None:
    db.delete(_own_scheduled(db, ctx, scheduled_id))
    db.flush()


def due_scheduled(db: Session, now: datetime | None = None) -> list[uuid.UUID]:
    """Mail to send now. Mail whose sending was cut off is left for its writer to check."""
    now = now or datetime.now(UTC)
    db.execute(
        update(InboxScheduledMail)
        .where(
            InboxScheduledMail.status == ScheduledStatus.SENDING,
            InboxScheduledMail.claimed_at < now - SENDING_LIMIT,
        )
        .values(status=ScheduledStatus.UNSURE, error=f"Sending was interrupted. {UNSURE}")
    )
    return list(
        db.scalars(
            select(InboxScheduledMail.id)
            .where(
                InboxScheduledMail.status == ScheduledStatus.WAITING,
                InboxScheduledMail.send_at <= now,
            )
            .order_by(InboxScheduledMail.send_at)
        )
    )


def send_scheduled(
    sessions: sessionmaker[Session],
    scheduled_id: uuid.UUID,
    *,
    send: MailSender,
    file: SentFiler,
    limiter: RateLimiter,
) -> None:
    """Send mail that is due, if its writer still may. Safe to run twice: whoever claims it
    sends it, and a run that dies while sending never leads to a second one."""
    now = datetime.now(UTC)
    with sessions() as db:
        claimed = db.scalar(
            update(InboxScheduledMail)
            .where(
                InboxScheduledMail.id == scheduled_id,
                InboxScheduledMail.status == ScheduledStatus.WAITING,
                InboxScheduledMail.send_at <= now,
            )
            .values(status=ScheduledStatus.SENDING, claimed_at=now)
            .returning(InboxScheduledMail.id)
        )
        db.commit()  # before it goes out
    if claimed is None:
        return
    with sessions() as db:
        row = db.get(InboxScheduledMail, scheduled_id)
        if row is None:
            return  # the member or the mailbox was removed just now
        try:
            result, filing = _send_row(db, row, send, limiter, now)
        except RateLimitedError:
            row.status = ScheduledStatus.WAITING  # beat tries again within the minute
        except ServiceError as exc:
            unsure = isinstance(exc.__cause__, SmtpUnsureError)
            row.status = ScheduledStatus.UNSURE if unsure else ScheduledStatus.FAILED
            row.error = str(exc)
        else:
            if result.refused:
                row.status = ScheduledStatus.PARTLY
                row.error = f"Sent, but the mail server refused {', '.join(result.refused)}."
            else:
                db.execute(delete(InboxScheduledMail).where(InboxScheduledMail.id == row.id))
            db.commit()
            file(filing)
            return
        db.commit()


def _send_row(
    db: Session, row: InboxScheduledMail, send: MailSender, limiter: RateLimiter, now: datetime
) -> tuple[SendOut, Filing]:
    user = db.get_one(User, row.user_id)
    ctx = member_context(db, row.organization_id, user)
    if ctx is None or not user.is_active:
        raise PermissionDeniedError("You no longer have access to this organization.")
    try:
        account = _granted_account(db, ctx, row.account_id)
    except NotFoundError as exc:
        raise NotFoundError("You no longer have access to this mailbox.") from exc
    ctx.require(Permission.INBOX_REPLY)
    _can_send(account)
    limiter.hit("inbox-send", str(account.id), limit=SENDS_PER_HOUR, window_seconds=3600)
    original = db.scalar(
        select(InboxMessage).where(
            InboxMessage.id == row.original_id, InboxMessage.account_id == account.id
        )
    )
    mail = reply_mail.finished_mail(row.message_id, row.details["recipients"], row.raw, now)
    return _deliver(db, ctx, Prepared(account, mail, original, row.details), send)


def download_attachment(
    db: Session, ctx: OrgContext, message_id: uuid.UUID, part: str, open_source: SourceOpener
) -> tuple[bytes, str]:
    """An attachment's content and file name, read from the mail server."""
    message, folder, account = _readable(db, ctx, message_id)
    listed = next((a for a in message.attachments if a.get("part") == part), None)
    if listed is None:
        raise NotFoundError("Attachment not found.")
    found = _attachment(_fetch(account, folder, message, open_source, "downloaded"), listed)
    return found.data, found.filename


def list_signatures(db: Session, ctx: OrgContext) -> list[SignatureOut]:
    """The member's signature for each mailbox they may read; empty where they have none."""
    ctx.require(Permission.INBOX_REPLY)
    rows = db.execute(
        select(InboxSignature.account_id, InboxSignature.html).where(
            InboxSignature.organization_id == ctx.organization.id,
            InboxSignature.user_id == ctx.user.id,
        )
    )
    saved = {account_id: html for account_id, html in rows}
    return [
        SignatureOut(account_id=account_id, html=saved.get(account_id, ""))
        for account_id in sorted(granted_accounts(db, ctx))
    ]


def set_signature(db: Session, ctx: OrgContext, account_id: uuid.UUID, html: str) -> SignatureOut:
    """Save the member's signature for a mailbox. Images only from https: addresses."""
    account = _granted_account(db, ctx, account_id)
    ctx.require(Permission.INBOX_REPLY)
    clean = sanitize_html(html, images=("https",))
    if not html_to_text(clean):
        clean = ""
    db.execute(
        insert(InboxSignature)
        .values(
            organization_id=ctx.organization.id,
            account_id=account.id,
            user_id=ctx.user.id,
            html=clean,
        )
        .on_conflict_do_update(
            index_elements=["account_id", "user_id"],
            set_={"html": clean, "updated_at": func.now()},
        )
    )
    db.flush()
    return SignatureOut(account_id=account.id, html=clean)


def find_contacts(db: Session, ctx: OrgContext, text: str) -> list[AddressOut]:
    """People mail came from, or went to from a Sent folder, in the mailboxes the member may
    read, whose address or a word of whose name starts with `text`: the newest first.

    shortcut: scans the organization's copied mail for each lookup; a trigram index on the
    addresses if lookups grow slow.
    """
    prefix = text.strip().lower()
    granted = granted_accounts(db, ctx)
    if not prefix or not granted:
        return []
    like = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"

    def matches(name: Any, address: Any) -> Any:
        return or_(
            func.lower(address).like(like, escape="\\"),
            func.lower(name).like(like, escape="\\"),
            func.lower(name).like(f"% {like}", escape="\\"),
        )

    readable = (
        InboxMessage.organization_id == ctx.organization.id,
        InboxMessage.account_id.in_(granted),
    )
    senders = select(
        InboxMessage.from_name.label("name"),
        InboxMessage.from_address.label("address"),
        InboxMessage.received_at.label("at"),
    ).where(
        *readable,
        InboxMessage.from_address.is_not(None),
        matches(InboxMessage.from_name, InboxMessage.from_address),
    )
    to = func.jsonb_array_elements(InboxMessage.to_addresses).table_valued(
        column("value", JSONB), joins_implicitly=True
    )
    name, address = to.c.value["name"].astext, to.c.value["address"].astext
    recipients = (
        select(name.label("name"), address.label("address"), InboxMessage.received_at.label("at"))
        .join(InboxFolder, InboxFolder.id == InboxMessage.folder_id)
        .join(to, true())
        .where(
            *readable,
            InboxFolder.role == InboxFolderRole.SENT,
            address.is_not(None),
            matches(name, address),
        )
    )
    both = union_all(senders, recipients).subquery()
    newest = (
        select(both.c.name, both.c.address, both.c.at)
        .ext(distinct_on(func.lower(both.c.address)))
        .order_by(func.lower(both.c.address), both.c.at.desc())
        .subquery()
    )
    rows = db.execute(
        select(newest.c.name, newest.c.address).order_by(newest.c.at.desc()).limit(CONTACTS_SHOWN)
    )
    return [AddressOut(name=row.name, address=row.address) for row in rows]


def count_unread(db: Session, organization_id: uuid.UUID, user_id: uuid.UUID) -> int:
    """Unread mail in the Inboxes this member may read (the badge on the navigation)."""
    return (
        db.scalar(
            select(func.count())
            .select_from(InboxMessage)
            .join(InboxFolder, InboxFolder.id == InboxMessage.folder_id)
            .join(
                InboxAccountAccess,
                (InboxAccountAccess.account_id == InboxMessage.account_id)
                & (InboxAccountAccess.user_id == user_id),
            )
            .where(
                InboxMessage.organization_id == organization_id,
                InboxFolder.role == InboxFolderRole.INBOX,
                InboxMessage.seen.is_(False),
            )
        )
        or 0
    )
