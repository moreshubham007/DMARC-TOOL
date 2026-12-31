"""Mail written in the inbox: new mail, replies and forwards, as the MIME message to send.

Mail we received is untrusted. Names and subjects are put on one line before they become
headers (older Pythons let a line break in a header value start a new header), and HTML,
whether the member wrote it or it is quoted from the original, is sanitized like received mail.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from email import policy
from email.errors import HeaderParseError
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid
from html import escape

from app.database.models import InboxMessage
from app.inbox.mime import MESSAGE_ID, html_to_text, sanitize_html

MAX_REFERENCES = 20  # message ids kept in References: the thread's first and the latest
# 7bit: text that isn't plain ASCII goes quoted-printable or base64, which every server
# relays. SMTP line endings (CRLF), which IMAP APPEND wants too.
POLICY = policy.SMTP.clone(cte_type="7bit")
WEB_IMAGES = ("http", "https")  # a quoted original's inline (cid:) images aren't carried over
_CONTENT_TYPE = re.compile(r"[a-z0-9][\w.+-]*/[a-z0-9][\w.+-]*")

Contact = dict[str, str | None]  # {"name": ..., "address": ...}, as messages store addresses


@dataclass(frozen=True)
class Attachment:
    filename: str
    content_type: str  # as the browser or the original gave it
    data: bytes


@dataclass(frozen=True)
class Mail:
    message_id: str  # its own Message-ID, to find its copy in Sent
    to: list[Contact]
    cc: list[Contact]
    bcc: list[Contact]
    raw: bytes  # with its Bcc header: filed in Sent, and sent by Gmail and Microsoft, which drop it
    delivered: bytes  # without it, for SMTP servers: Bcc is only on the envelope

    @property
    def recipients(self) -> list[str]:
        return list(dict.fromkeys(str(c["address"]) for c in self.to + self.cc + self.bcc))


def finished_mail(message_id: str, recipients: list[str], raw: bytes, now: datetime) -> Mail:
    """A `Mail.raw` kept to send later, as the Mail to send now: dated `now`."""
    head, end, body = raw.partition(b"\r\n\r\n")
    date = f"Date: {format_datetime(now)}".encode()
    head = re.sub(rb"(?m)^Date: [^\r\n]*", date, head, count=1)
    public = re.sub(rb"\r\nBcc:[^\r\n]*(\r\n[ \t][^\r\n]*)*", b"", head)
    to: list[Contact] = [{"name": None, "address": address} for address in recipients]
    return Mail(message_id, to, [], [], head + end + body, public + end + body)


def _one_line(text: str | None) -> str:
    return " ".join((text or "").split())


def _address(contact: Contact) -> Address | None:
    """The contact as a header address, or None if it can't be one."""
    address = (contact.get("address") or "").strip()
    if "@" not in address or not address.isascii():  # others need SMTPUTF8, which few offer
        return None
    try:
        return Address(display_name=_one_line(contact.get("name")), addr_spec=address)
    except (ValueError, IndexError, HeaderParseError):
        return None


def is_address(contact: Contact) -> bool:
    return _address(contact) is not None


def _kept(contacts: Sequence[Contact], seen: set[str]) -> list[Contact]:
    """The contacts that are addresses, once each, as messages store them."""
    kept: list[Contact] = []
    for contact in contacts:
        address = _address(contact)
        if address is None or address.addr_spec.lower() in seen:
            continue
        seen.add(address.addr_spec.lower())
        kept.append({"name": address.display_name or None, "address": address.addr_spec})
    return kept


def recipients(
    message: InboxMessage, own_address: str, *, reply_all: bool
) -> tuple[list[Contact], list[Contact]]:
    """To and Cc a reply starts with (the member can change them).

    Reply: the sender, or their Reply-To. Reply all: also everyone else on To and Cc. Never
    the mailbox itself; answering its own mail (in Sent) goes to the people it went to.
    """
    sender: Contact = {"name": message.from_name, "address": message.from_address}
    if (message.from_address or "").strip().lower() == own_address.strip().lower():
        direct, others = list(message.to_addresses), []
    else:
        direct, others = list(message.reply_to_addresses or [sender]), list(message.to_addresses)
    seen = {own_address.strip().lower()}
    to = _kept(direct + others if reply_all else direct, seen)
    return to, _kept(message.cc_addresses if reply_all else [], seen)


def threading(message: InboxMessage) -> tuple[str | None, str | None]:
    """In-Reply-To and References of a reply (RFC 5322 section 3.6.4)."""
    parent = next(iter(MESSAGE_ID.findall(message.message_id or "")), None)
    chain = MESSAGE_ID.findall(message.references_header or message.in_reply_to or "")
    if parent:
        chain.append(parent)
    if len(chain) > MAX_REFERENCES:
        chain = chain[:1] + chain[-(MAX_REFERENCES - 1) :]
    return parent, " ".join(chain) or None


def _message_id(own_address: str) -> str:
    domain = own_address.rpartition("@")[2]
    try:
        domain = domain.encode("idna").decode("ascii")
    except UnicodeError:
        domain = "localhost"
    return make_msgid(domain=domain)  # with a domain, so our own host name never shows


def _people(contacts: Sequence[Contact]) -> str:
    shown = []
    for contact in contacts:
        name, address = _one_line(contact.get("name")), _one_line(contact.get("address"))
        if name or address:
            shown.append(f"{name} <{address}>" if name and address else name or address)
    return "; ".join(shown)


def _quoted(message: InboxMessage) -> str:
    """The original below an Outlook-style header: From, Sent, To, Cc and Subject."""
    when = (message.sent_at or message.received_at).astimezone(UTC)
    header = (
        ("From", _people([{"name": message.from_name, "address": message.from_address}])),
        ("Sent", f"{when:%A, %d %B %Y %H:%M} UTC"),
        ("To", _people(message.to_addresses)),
        ("Cc", _people(message.cc_addresses)),
        ("Subject", _one_line(message.subject)),
    )
    lines = "<br>".join(f"<b>{name}:</b> {escape(value)}" for name, value in header if value)
    if message.body_html:
        original = sanitize_html(message.body_html, images=WEB_IMAGES)
    else:
        original = f'<div style="white-space: pre-wrap">{escape(message.body_text or "")}</div>'
    return f"<hr><p>{lines}</p>{original}"


def _content_type(value: str) -> tuple[str, str]:
    """A file's type as given, if it is a plain one; else generic bytes. A message/rfc822
    part can't be base64, which attached bytes are, so an attached message goes as bytes."""
    kind = value.strip().lower()
    if not _CONTENT_TYPE.fullmatch(kind) or kind.startswith(("message/", "multipart/")):
        kind = "application/octet-stream"
    maintype, _, subtype = kind.partition("/")
    return maintype, subtype


def _filename(name: str) -> str:
    return _one_line(name.replace("\\", "/").rsplit("/", 1)[-1])[:255] or "attachment"


def build_mail(
    *,
    own_address: str,
    own_name: str | None,
    to: Sequence[Contact],
    cc: Sequence[Contact],
    bcc: Sequence[Contact],
    subject: str,
    html: str,
    now: datetime,
    original: InboxMessage | None = None,
    forward: bool = False,
    attachments: Sequence[Attachment] = (),
) -> Mail:
    """Mail written in the composer: new, a reply to `original` or a forward of it.

    The HTML is sanitized, and a reply or forward quotes the original below it. It goes as
    HTML and plain text, with the attachments. Contacts that aren't addresses are left out;
    the caller checks them first.
    """
    msg = EmailMessage(policy=POLICY)
    msg["From"] = _address({"name": own_name, "address": own_address}) or own_address
    seen: set[str] = set()
    lists = {"To": _kept(to, seen), "Cc": _kept(cc, seen), "Bcc": _kept(bcc, seen)}
    for header, contacts in lists.items():
        if contacts:
            msg[header] = [_address(c) for c in contacts]
    msg["Subject"] = _one_line(subject)
    msg["Date"] = format_datetime(now)
    msg["Message-ID"] = message_id = _message_id(own_address)
    if original is not None and not forward:
        parent, references = threading(original)
        if parent:
            msg["In-Reply-To"] = parent
        if references:
            msg["References"] = references
    body = sanitize_html(html, images=WEB_IMAGES)
    if original is not None:
        body += _quoted(original)
    msg.set_content(f"{html_to_text(body)}\n")
    msg.add_alternative(f"<!DOCTYPE html><html><body>{body}</body></html>\n", subtype="html")
    for attachment in attachments:
        maintype, subtype = _content_type(attachment.content_type)
        msg.add_attachment(
            attachment.data,
            maintype=maintype,
            subtype=subtype,
            filename=_filename(attachment.filename),
        )
    raw = msg.as_bytes()
    if lists["Bcc"]:
        del msg["Bcc"]
    delivered = msg.as_bytes() if lists["Bcc"] else raw
    return Mail(message_id, lists["To"], lists["Cc"], lists["Bcc"], raw, delivered)
