"""Support chat: requests and cases, emailed to the support team, replies read back.

- A customer opens a ticket by picking a topic; the topic decides request or case.
- Every customer message is emailed to SUPPORT_EMAIL_ADDRESS with the reference and a
  secret tag in the subject, e.g. "[CASE-1043 #1a2b3c4d5e6f]", and Reply-To set to the
  reply mailbox.
- read_replies() (run every minute by app/workers/tasks.py) reads that mailbox. An
  email whose subject carries a valid tag becomes a support message in the chat. The tag
  is an HMAC of the ticket id, so knowing a ticket number is not enough to post into
  somebody's chat.
- A waiting ticket is due a reply within SUPPORT_REPLY_HOURS; one reminder per wait.
"""

import hashlib
import hmac
import html
import logging
import re
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import parseaddr

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.database.models import Organization, SupportMessage, SupportTicket, User
from app.database.models.enums import SupportAuthor, SupportKind, SupportStatus, SupportTopic
from app.ingestion.source import MailSource
from app.services.audit import record_audit
from app.services.email import OutgoingEmail
from app.services.errors import NotFoundError, ValidationError

logger = logging.getLogger(__name__)

TOPIC_KIND = {
    SupportTopic.QUESTION: SupportKind.REQUEST,
    SupportTopic.FEATURE_REQUEST: SupportKind.REQUEST,
    SupportTopic.ACCOUNT_CHANGE: SupportKind.REQUEST,
    SupportTopic.SOMETHING_BROKEN: SupportKind.CASE,
    SupportTopic.BILLING_PROBLEM: SupportKind.CASE,
    SupportTopic.REPORTS_MISSING: SupportKind.CASE,
}
TOPIC_LABELS = {
    SupportTopic.QUESTION: "Question",
    SupportTopic.FEATURE_REQUEST: "Feature request",
    SupportTopic.ACCOUNT_CHANGE: "Account change",
    SupportTopic.SOMETHING_BROKEN: "Something is broken",
    SupportTopic.BILLING_PROBLEM: "Billing problem",
    SupportTopic.REPORTS_MISSING: "Reports missing",
}
MAX_BODY = 5000
MAX_EMAIL_BYTES = 2 * 1024 * 1024  # larger replies (big attachments) are skipped
_TAG_RE = re.compile(r"\[(?:REQ|CASE)-(\d+) #([0-9a-f]{12})\]")
# Where the quoted original starts in a reply ("On ... wrote:" is handled separately).
_QUOTE_RE = re.compile(r"^(>|-{2,} ?Original Message|_{10,}|From: )", re.IGNORECASE)


def reference(ticket: SupportTicket) -> str:
    return f"{'REQ' if ticket.kind == SupportKind.REQUEST else 'CASE'}-{ticket.number}"


def _tag_token(ticket_id: uuid.UUID) -> str:
    key = get_settings().app_secret_key.get_secret_value().encode()
    return hmac.new(key, f"support-ticket:{ticket_id}".encode(), hashlib.sha256).hexdigest()[:12]


def subject_tag(ticket: SupportTicket) -> str:
    return f"[{reference(ticket)} #{_tag_token(ticket.id)}]"


def _text(body: str) -> str:
    body = body.strip()
    if not body:
        raise ValidationError("Write a message first.")
    return body[:MAX_BODY]


def _start_wait(ticket: SupportTicket, now: datetime) -> None:
    ticket.status = SupportStatus.WAITING
    ticket.reply_due_at = now + timedelta(hours=get_settings().support_reply_hours)
    ticket.reminder_sent_at = None


def is_overdue(ticket: SupportTicket, now: datetime) -> bool:
    return (
        ticket.status == SupportStatus.WAITING
        and ticket.reply_due_at is not None
        and ticket.reply_due_at < now
    )


# --------------------------------------------------------------------------- customers


def open_ticket(
    db: Session,
    *,
    user: User,
    organization_id: uuid.UUID,
    topic: SupportTopic,
    body: str,
    now: datetime | None = None,
) -> SupportTicket:
    now = now or datetime.now(UTC)
    ticket = SupportTicket(
        kind=TOPIC_KIND[topic],
        topic=topic,
        user_id=user.id,
        organization_id=organization_id,
        requester_email=user.email,
    )
    _start_wait(ticket, now)
    db.add(ticket)
    db.flush()  # the database assigns the number
    db.add(SupportMessage(ticket_id=ticket.id, author=SupportAuthor.CUSTOMER, body=_text(body)))
    db.flush()
    return ticket


def _own(db: Session, ticket_id: uuid.UUID, user: User) -> SupportTicket:
    ticket = db.get(SupportTicket, ticket_id)
    if ticket is None or ticket.user_id != user.id:
        raise NotFoundError("Conversation not found.")
    return ticket


def get_for_user(db: Session, ticket_id: uuid.UUID, user: User) -> SupportTicket:
    return _own(db, ticket_id, user)


def add_customer_message(
    db: Session, ticket_id: uuid.UUID, user: User, body: str, *, now: datetime | None = None
) -> SupportTicket:
    """A new message restarts the reply clock unless one is already running."""
    ticket = _own(db, ticket_id, user)
    db.add(SupportMessage(ticket_id=ticket.id, author=SupportAuthor.CUSTOMER, body=_text(body)))
    if ticket.status != SupportStatus.WAITING:
        _start_wait(ticket, now or datetime.now(UTC))
    ticket.updated_at = now or datetime.now(UTC)
    db.flush()
    return ticket


def list_for_user(db: Session, user: User) -> list[SupportTicket]:
    return list(
        db.scalars(
            select(SupportTicket)
            .where(SupportTicket.user_id == user.id)
            .order_by(SupportTicket.updated_at.desc())
        )
    )


def messages(db: Session, ticket_id: uuid.UUID) -> list[SupportMessage]:
    return list(
        db.scalars(
            select(SupportMessage)
            .where(SupportMessage.ticket_id == ticket_id)
            .order_by(SupportMessage.created_at, SupportMessage.id)
        )
    )


# --------------------------------------------------------------------------- emails


def _reply_address() -> str:
    s = get_settings()
    return s.support_reply_address or s.support_email_address


def _when(at: datetime | None) -> str:
    return at.astimezone(UTC).strftime("%d %b %Y %H:%M UTC") if at else "-"


def notification_email(
    ticket: SupportTicket, body: str, organization_name: str | None
) -> OutgoingEmail | None:
    """The email telling the support team about a customer message. None if not set up."""
    to = get_settings().support_email_address
    if not to:
        return None
    return OutgoingEmail(
        to=to,
        subject=f"{subject_tag(ticket)} {TOPIC_LABELS[ticket.topic]}",
        reply_to=_reply_address(),
        body=(
            f"{reference(ticket)} ({TOPIC_LABELS[ticket.topic]}) from {ticket.requester_email}"
            f" ({organization_name or 'no organization'})\n"
            f"Reply due by {_when(ticket.reply_due_at)}\n\n"
            f"{body}\n\n"
            "-- \nReply to this email to answer in the customer's chat. Keep the tag in the "
            "subject; write above the quoted text.\n"
        ),
    )


def reminder_email(ticket: SupportTicket) -> OutgoingEmail | None:
    to = get_settings().support_email_address
    if not to:
        return None
    return OutgoingEmail(
        to=to,
        subject=f"{subject_tag(ticket)} Overdue: no reply yet",
        reply_to=_reply_address(),
        body=(
            f"{reference(ticket)} from {ticket.requester_email} was due a reply by "
            f"{_when(ticket.reply_due_at)}. Reply to this email to answer in their chat.\n"
        ),
    )


def organization_name(db: Session, ticket: SupportTicket) -> str | None:
    if ticket.organization_id is None:
        return None
    return db.scalar(select(Organization.name).where(Organization.id == ticket.organization_id))


def send_overdue_reminders(
    db: Session, send: Callable[[OutgoingEmail], None], now: datetime | None = None
) -> int:
    """One reminder per wait for each ticket past its reply time."""
    now = now or datetime.now(UTC)
    due = db.scalars(
        select(SupportTicket).where(
            SupportTicket.status == SupportStatus.WAITING,
            SupportTicket.reply_due_at < now,
            SupportTicket.reminder_sent_at.is_(None),
        )
    ).all()
    sent = 0
    for ticket in due:
        email = reminder_email(ticket)
        if email is None:
            return 0  # no support address configured
        send(email)
        ticket.reminder_sent_at = now
        sent += 1
    db.flush()
    return sent


# --------------------------------------------------------------------------- replies


def reply_text(message: EmailMessage) -> str:
    """The new text of an email reply: the plain (or de-tagged HTML) body, without the
    quoted original below it."""
    part = message.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    text = str(part.get_content())
    if part.get_content_type() == "text/html":
        text = re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", text)
        text = html.unescape(re.sub(r"(?is)<(script|style).*?</\1>|<[^>]+>", "", text))
    return strip_quoted(text)[:MAX_BODY]


def strip_quoted(text: str) -> str:
    """A reply's text without the quoted original below it (also used for AI summaries)."""
    kept: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if _QUOTE_RE.match(stripped) or stripped.endswith("wrote:"):
            if not stripped.startswith("On ") and kept and kept[-1].strip().startswith("On "):
                kept.pop()  # "On <date>, <name>" wrapped before "wrote:"
            break
        kept.append(line.rstrip())
    return "\n".join(kept).strip()


def record_reply(db: Session, raw: bytes) -> SupportMessage | None:
    """Turn one email from the reply mailbox into a support message, or ignore it."""
    message = BytesParser(policy=policy.default).parsebytes(raw)
    assert isinstance(message, EmailMessage)  # noqa: S101  # policy.default guarantees it
    match = _TAG_RE.search(str(message.get("Subject", "")))
    if match is None:
        return None
    sender = parseaddr(str(message.get("From", "")))[1].lower()
    if sender == get_settings().smtp_from_address.lower():
        return None  # our own notification, when both addresses share a mailbox
    ticket = db.scalar(select(SupportTicket).where(SupportTicket.number == int(match[1])))
    if ticket is None or not hmac.compare_digest(match[2], _tag_token(ticket.id)):
        logger.warning("Support reply ignored: unknown ticket or wrong tag")
        return None
    message_id = str(message.get("Message-ID", "")).strip()[:998] or None
    if message_id and db.scalar(
        select(SupportMessage.id).where(SupportMessage.email_message_id == message_id)
    ):
        return None
    body = reply_text(message)
    if not body:
        return None
    reply = SupportMessage(
        ticket_id=ticket.id, author=SupportAuthor.SUPPORT, body=body, email_message_id=message_id
    )
    db.add(reply)
    ticket.status = SupportStatus.ANSWERED
    ticket.reply_due_at = None
    ticket.reminder_sent_at = None
    db.flush()
    return reply


def read_replies(source: MailSource, session: Callable[[], Session], limit: int = 50) -> int:
    """Read new emails from the reply mailbox. Each is marked read only after its outcome
    is committed, so a crash never loses a reply."""
    added = 0
    source.open()
    try:
        for ref in source.list_pending(limit):
            if ref.size <= MAX_EMAIL_BYTES:
                raw = source.fetch(ref.uid)
                with session() as db:
                    if record_reply(db, raw) is not None:
                        added += 1
                    db.commit()
            source.mark_processed(ref.uid)
    finally:
        source.close()
    return added


# --------------------------------------------------------------------------- platform admin


def list_all(
    db: Session, *, include_closed: bool = False
) -> list[tuple[SupportTicket, str | None]]:
    query = (
        select(SupportTicket, Organization.name)
        .outerjoin(Organization, Organization.id == SupportTicket.organization_id)
        .order_by(SupportTicket.reply_due_at.asc().nulls_last(), SupportTicket.updated_at.desc())
    )
    if not include_closed:
        query = query.where(SupportTicket.status != SupportStatus.CLOSED)
    # shortcut: not paginated; add paging once open tickets run into the hundreds.
    return [(ticket, name) for ticket, name in db.execute(query).all()]


def get(db: Session, ticket_id: uuid.UUID) -> SupportTicket:
    ticket = db.get(SupportTicket, ticket_id)
    if ticket is None:
        raise NotFoundError("Conversation not found.")
    return ticket


def close(db: Session, ticket_id: uuid.UUID, *, actor: User) -> SupportTicket:
    ticket = get(db, ticket_id)
    ticket.status = SupportStatus.CLOSED
    ticket.reply_due_at = None
    ticket.reminder_sent_at = None
    record_audit(
        db,
        action="platform.support_ticket_closed",
        organization_id=None,
        actor_user_id=actor.id,
        target_type="support_ticket",
        target_id=ticket.id,
        details={"reference": reference(ticket)},
    )
    return ticket
