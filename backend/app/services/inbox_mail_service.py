"""The master inbox's mail: folders, lists and search, reading, flags, mail actions
(delete, archive, junk, move), attachments, replies.

Only members given access to a mailbox see its mail; anyone else gets 404, as for another
organization's data. Changing mail (a mark, a move) or replying also needs INBOX_REPLY
(analysts and above): it acts on the mailbox itself, for everyone who uses it.
"""

import base64
import imaplib
import logging
import mimetypes
import re
import uuid
from collections import defaultdict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from sqlalchemy import func, select, tuple_
from sqlalchemy.orm import Session

from app.core.crypto import DecryptionError
from app.core.rate_limit import RateLimiter
from app.database.models import InboxAccount, InboxAccountAccess, InboxFolder, InboxMessage
from app.database.models.enums import (
    AiLabel,
    InboxAccountStatus,
    InboxFolderRole,
    InboxProvider,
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
from app.inbox.mime import find_attachment
from app.inbox.smtp import SmtpAuthError, SmtpError, SmtpRefusedError
from app.inbox.sync import ROLE_ORDER, claim_due_accounts
from app.schemas.inbox import (
    AddressOut,
    AttachmentOut,
    FolderOut,
    MailAction,
    MessageOut,
    MessagePage,
    MessageSummaryOut,
    RecipientsOut,
    ReplyOut,
)
from app.services.audit import record_audit
from app.services.errors import ConflictError, NotFoundError, UnavailableError, ValidationError
from app.services.inbox_service import granted_accounts
from app.services.org_service import OrgContext
from app.services.permissions import Permission

logger = logging.getLogger(__name__)

# A download fetches the whole message again (attachments are not stored), up to this size.
DOWNLOAD_LIMIT = 50 * 1024 * 1024
MAX_SEARCH_TERMS = 8
REPLIES_PER_HOUR = 60  # per mailbox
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
Sort = Literal["date", "from", "subject", "size"]
SORTS: dict[str, Any] = {
    "date": InboxMessage.received_at,
    "from": func.lower(func.coalesce(InboxMessage.from_name, InboxMessage.from_address, "")),
    "subject": func.lower(func.coalesce(InboxMessage.subject, "")),
    "size": InboxMessage.size,
}
_TERM = re.compile(r"[\w@.+-]+")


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
# Sends a message from the mailbox; returns the recipients its server refused.
MailSender = Callable[[InboxAccount, list[str], bytes], list[str]]
# After a reply went out: its copy in Sent and the answered mark, on the mail server.
ReplyFiler = Callable[[uuid.UUID, reply_mail.Reply], None]
SyncQueue = Callable[[list[uuid.UUID]], None]  # starts the syncs of mailboxes just leased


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


def queue_reply_filing(message_id: uuid.UUID, sent: reply_mail.Reply) -> None:
    from app.workers.celery_app import FILE_REPLY_TASK_NAME, MAILSYNC_QUEUE, celery_app

    try:
        celery_app.send_task(
            FILE_REPLY_TASK_NAME,
            args=[str(message_id), sent.message_id, base64.b64encode(sent.raw).decode()],
            queue=MAILSYNC_QUEUE,
            countdown=5,  # a server that keeps its own copy has filed it by then
        )
    except Exception:  # the reply went out; only its copy in Sent is missing
        logger.warning("Could not queue filing a reply in Sent", exc_info=True)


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


def search_query(text: str) -> str | None:
    """Every word typed as a prefix (to_tsquery syntax), so "inv" finds "invoice"."""
    terms = [t for t in (w.strip("@.+-_") for w in _TERM.findall(text.lower())) if t]
    return " & ".join(f"'{t}':*" for t in terms[:MAX_SEARCH_TERMS]) or None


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
) -> MessagePage:
    """One folder; every Inbox; or, `everywhere`, every folder the user may read.

    By date, `cursor` continues after the last message shown, so mail arriving or leaving in
    the meantime never shifts what comes next. Other orders continue from an offset.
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
    if q and (query := search_query(q)):
        filters.append(InboxMessage.search.op("@@")(func.to_tsquery("simple", query)))
    total = db.scalar(select(func.count()).select_from(InboxMessage).where(*filters)) or 0
    after = _cursor(cursor, sort)
    key = SORTS[sort]
    order = [key.asc() if ascending else key.desc()]
    if sort != "date":
        order.append(InboxMessage.received_at.desc())
    order.append(InboxMessage.id.asc() if ascending and sort == "date" else InboxMessage.id.desc())
    stmt = (
        select(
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
            (func.jsonb_array_length(InboxMessage.attachments) > 0).label("has_attachments"),
            InboxMessage.ai_label,
            InboxMessage.size,
            InboxMessage.to_addresses,
        )
        .join(InboxAccount, InboxAccount.id == InboxMessage.account_id)
        .where(*filters)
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
    items = [
        MessageSummaryOut.model_validate(
            dict(row._mapping)
            | {"to_preview": row.to_addresses[:TO_PREVIEW], "to_count": len(row.to_addresses)}
        )
        for row in rows
    ]
    return MessagePage(items=items, total=total, next_cursor=next_cursor)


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
) -> tuple[int, Pushes]:
    """Do what Outlook's buttons do to these messages. Returns how many changed.

    Read and flagged marks change here at once and are returned to push (FlagPush), one
    mailbox each. Moves and deletes happen on the mail server first, one folder at a time;
    each folder's change is saved here as soon as its server made it, so when a later one
    fails, the error is raised and what was done stays done.
    """
    rows = db.execute(
        select(InboxMessage, InboxFolder)
        .join(InboxFolder, InboxFolder.id == InboxMessage.folder_id)
        .where(
            InboxMessage.id.in_(ids),
            InboxMessage.organization_id == ctx.organization.id,
            InboxMessage.account_id.in_(granted_accounts(db, ctx)),
        )
        .order_by(InboxFolder.name, InboxMessage.uid)  # each folder in turn, in a known order
    ).all()
    if len(rows) != len(set(ids)):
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
    """The name this mailbox's own mail goes out under, from its newest message in Sent."""
    return db.scalar(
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


def reply(
    db: Session,
    ctx: OrgContext,
    message_id: uuid.UUID,
    *,
    text: str,
    reply_all: bool,
    send: MailSender,
    limiter: RateLimiter,
    now: datetime | None = None,
) -> tuple[ReplyOut, reply_mail.Reply]:
    """Send a plain-text reply from the message's mailbox and mark the message answered.

    Returns the sent reply too, to be filed in Sent (ReplyFiler) once this is committed.
    """
    message, _, account = _readable(db, ctx, message_id)
    ctx.require(Permission.INBOX_REPLY)
    if not text.strip():
        raise ValidationError("Write your reply first.")
    if account.provider == InboxProvider.IMAP and not (account.smtp_host and account.smtp_port):
        raise ValidationError(
            f"{account.email_address} was connected without an SMTP server, so it can only "
            "read mail. Reconnect it with its SMTP server to reply."
        )
    if account.status == InboxAccountStatus.AUTH_FAILED:
        raise ValidationError(
            f"{account.email_address} can't sign in, so it can't send. Reconnect the mailbox."
        )
    sent = reply_mail.build(
        message,
        own_address=account.email_address,
        own_name=_sender_name(db, account),
        text=text,
        reply_all=reply_all,
        now=now or datetime.now(UTC),
    )
    if not sent.to:
        raise ValidationError("This message has no address to reply to.")
    limiter.hit("inbox-reply", str(account.id), limit=REPLIES_PER_HOUR, window_seconds=3600)
    try:
        refused = send(account, sent.recipients, sent.raw)
    except SmtpAuthError as exc:
        raise ValidationError(f"{exc} Reconnect the mailbox.") from exc
    except DecryptionError as exc:
        raise ValidationError(
            f"{account.email_address} can't sign in to send mail. Reconnect the mailbox."
        ) from exc
    except SmtpRefusedError as exc:
        raise ValidationError(str(exc)) from exc
    except SmtpError as exc:
        raise UnavailableError(f"{exc} Your reply wasn't sent; try again.") from exc
    except ValidationError as exc:  # the SSRF guard: the SMTP server's name no longer checks out
        raise ValidationError(f"{exc} Your reply wasn't sent.") from exc
    message.answered = True
    record_audit(
        db,
        action="inbox.reply_sent",
        organization_id=ctx.organization.id,
        actor_user_id=ctx.user.id,
        target_type="inbox_account",
        target_id=account.id,
        details={"email_address": account.email_address, "recipients": sent.recipients},
    )
    db.flush()
    return ReplyOut(refused=refused), sent


def download_attachment(
    db: Session, ctx: OrgContext, message_id: uuid.UUID, part: str, open_source: SourceOpener
) -> tuple[bytes, str]:
    """An attachment's content and file name, read from the mail server."""
    message, folder, account = _readable(db, ctx, message_id)
    listed = next((a for a in message.attachments if a.get("part") == part), None)
    if listed is None:
        raise NotFoundError("Attachment not found.")
    if message.size > DOWNLOAD_LIMIT:
        raise ValidationError("This message is too large to download here. Use your mail app.")
    try:
        source = open_source(account)
    except (ImapAuthError, DecryptionError) as exc:
        raise ValidationError(
            f"{account.email_address} can't sign in, so its attachments can't be downloaded. "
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
    found = find_attachment(fetched[0].raw, part) if fetched else None
    if found is None:
        raise NotFoundError("This attachment is no longer in the mailbox.")
    data, filename, content_type = found
    name = filename or listed.get("filename")
    return data, name or f"attachment{mimetypes.guess_extension(content_type) or ''}"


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
