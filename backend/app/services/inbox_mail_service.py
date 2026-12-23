"""The master inbox's mail: folders, lists and search, reading, flags and attachments.

Only members given access to a mailbox see its mail; anyone else gets 404, as for another
organization's data. Changing a read or flagged mark also needs INBOX_REPLY (analysts and
above): it changes the mailbox itself, for everyone who uses it.
"""

import imaplib
import logging
import mimetypes
import re
import uuid
from collections.abc import Callable
from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.crypto import DecryptionError
from app.database.models import InboxAccount, InboxAccountAccess, InboxFolder, InboxMessage
from app.database.models.enums import InboxFolderRole
from app.inbox.imap_client import (
    MAX_MESSAGE_BYTES,
    FetchedMessage,
    FolderStatus,
    ImapAuthError,
    ImapError,
    ImapFolderError,
)
from app.inbox.mime import find_attachment
from app.inbox.sync import ROLE_ORDER
from app.schemas.analytics import Page
from app.schemas.inbox import (
    AddressOut,
    AttachmentOut,
    FolderOut,
    MessageOut,
    MessageSummaryOut,
)
from app.services.errors import ConflictError, NotFoundError, UnavailableError, ValidationError
from app.services.inbox_service import granted_accounts
from app.services.org_service import OrgContext
from app.services.permissions import Permission

logger = logging.getLogger(__name__)

# A download fetches the whole message again (attachments are not stored), up to this size.
DOWNLOAD_LIMIT = 50 * 1024 * 1024
MAX_SEARCH_TERMS = 8
_TERM = re.compile(r"[\w@.+-]+")


class MessageSource(Protocol):
    def examine(self, name: str) -> FolderStatus: ...
    def fetch(self, uids: list[int], limit: int = MAX_MESSAGE_BYTES) -> list[FetchedMessage]: ...
    def close(self) -> None: ...


SourceOpener = Callable[[InboxAccount], MessageSource]
FlagPush = Callable[[uuid.UUID, list[str]], None]  # copies changed marks to the mail server


def queue_flag_push(message_id: uuid.UUID, fields: list[str]) -> None:
    from app.workers.celery_app import MAILSYNC_QUEUE, PUSH_FLAGS_TASK_NAME, celery_app

    try:
        celery_app.send_task(
            PUSH_FLAGS_TASK_NAME, args=[str(message_id), fields], queue=MAILSYNC_QUEUE
        )
    except Exception:  # the change is saved here; the mail server just won't hear of it
        logger.warning("Could not queue a flag change for the mail server", exc_info=True)


def search_query(text: str) -> str | None:
    """Every word typed as a prefix (to_tsquery syntax), so "inv" finds "invoice"."""
    terms = [t for t in (w.strip("@.+-_") for w in _TERM.findall(text.lower())) if t]
    return " & ".join(f"'{t}':*" for t in terms[:MAX_SEARCH_TERMS]) or None


def list_folders(db: Session, ctx: OrgContext) -> list[FolderOut]:
    granted = granted_accounts(db, ctx)
    unread = (
        select(InboxMessage.folder_id, func.count().label("unread"))
        .where(
            InboxMessage.organization_id == ctx.organization.id,
            InboxMessage.account_id.in_(granted),
            InboxMessage.seen.is_(False),
        )
        .group_by(InboxMessage.folder_id)
        .subquery()
    )
    rows = db.execute(
        select(InboxFolder, InboxAccount.email_address, func.coalesce(unread.c.unread, 0))
        .join(InboxAccount, InboxAccount.id == InboxFolder.account_id)
        .outerjoin(unread, unread.c.folder_id == InboxFolder.id)
        .where(
            InboxFolder.organization_id == ctx.organization.id,
            InboxFolder.account_id.in_(granted),
        )
    ).all()
    rows = sorted(rows, key=lambda r: (r[1], ROLE_ORDER[r[0].role], r[0].display_name.lower()))
    return [
        FolderOut(id=f.id, account_id=f.account_id, name=f.display_name, role=f.role, unread=n)
        for f, _, n in rows
    ]


def list_messages(
    db: Session,
    ctx: OrgContext,
    *,
    folder_id: uuid.UUID | None = None,
    q: str | None = None,
    unread: bool = False,
    flagged: bool = False,
    page: int = 1,
    page_size: int = 50,
) -> Page[MessageSummaryOut]:
    """Newest first: one folder, or every Inbox the user may read."""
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
    else:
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
    if q and (query := search_query(q)):
        filters.append(InboxMessage.search.op("@@")(func.to_tsquery("simple", query)))
    total = db.scalar(select(func.count()).select_from(InboxMessage).where(*filters)) or 0
    rows = db.execute(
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
        )
        .join(InboxAccount, InboxAccount.id == InboxMessage.account_id)
        .where(*filters)
        .order_by(InboxMessage.received_at.desc(), InboxMessage.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    return Page(
        items=[MessageSummaryOut.model_validate(dict(row._mapping)) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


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
        to=[AddressOut.model_validate(a) for a in message.to_addresses],
        cc=[AddressOut.model_validate(a) for a in message.cc_addresses],
        reply_to=[AddressOut.model_validate(a) for a in message.reply_to_addresses],
        sent_at=message.sent_at,
        body_text=message.body_text,
        body_html=message.body_html,
        attachments=[AttachmentOut.model_validate(a) for a in message.attachments],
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
