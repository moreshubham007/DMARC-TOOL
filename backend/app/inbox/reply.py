"""Replies to a copied message: who they go to, their threading headers and their text.

Mail we received is untrusted. Names and subjects are put on one line before they become
headers (older Pythons let a line break in a header value start a new header), and a reply
only ever goes to people on the message it answers, so it can't be used to mail anyone else.
"""

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from email import policy
from email.errors import HeaderParseError
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid

from app.database.models import InboxMessage

MAX_REFERENCES = 20  # message ids kept in References: the thread's first and the latest
# 7bit: text that isn't plain ASCII goes quoted-printable or base64, which every server
# relays. SMTP line endings (CRLF), which IMAP APPEND wants too.
POLICY = policy.SMTP.clone(cte_type="7bit")
_REPLY_PREFIX = re.compile(r"re\s*(\[\d+\])?\s*:", re.IGNORECASE)
_MESSAGE_ID = re.compile(r"<[^<>\s]+>")

Contact = dict[str, str | None]  # {"name": ..., "address": ...}, as messages store addresses


@dataclass(frozen=True)
class Reply:
    message_id: str  # the reply's own Message-ID, to find its copy in Sent
    to: list[Contact]
    cc: list[Contact]
    raw: bytes  # exactly as sent

    @property
    def recipients(self) -> list[str]:
        return [str(c["address"]) for c in self.to + self.cc]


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


def recipients(
    message: InboxMessage, own_address: str, *, reply_all: bool
) -> tuple[list[Contact], list[Contact]]:
    """To and Cc of a reply.

    Reply: the sender, or their Reply-To. Reply all: also everyone else on To and Cc. Never
    the mailbox itself; answering its own mail (in Sent) goes to the people it went to.
    """
    own = own_address.strip().lower()
    sender: Contact = {"name": message.from_name, "address": message.from_address}
    if (message.from_address or "").strip().lower() == own:
        direct, others = list(message.to_addresses), []
    else:
        direct, others = list(message.reply_to_addresses or [sender]), list(message.to_addresses)
    to = direct + others if reply_all else direct
    cc = list(message.cc_addresses) if reply_all else []

    seen = {own}

    def keep(contacts: list[Contact]) -> list[Contact]:
        kept: list[Contact] = []
        for contact in contacts:
            address = _address(contact)
            if address is None or address.addr_spec.lower() in seen:
                continue
            seen.add(address.addr_spec.lower())
            kept.append({"name": address.display_name or None, "address": address.addr_spec})
        return kept

    return keep(to), keep(cc)


def subject(original: str | None) -> str:
    text = _one_line(original)
    return text if _REPLY_PREFIX.match(text) else f"Re: {text}".strip()


def threading(message: InboxMessage) -> tuple[str | None, str | None]:
    """In-Reply-To and References of a reply (RFC 5322 section 3.6.4)."""
    parent = next(iter(_MESSAGE_ID.findall(message.message_id or "")), None)
    chain = _MESSAGE_ID.findall(message.references_header or message.in_reply_to or "")
    if parent:
        chain.append(parent)
    if len(chain) > MAX_REFERENCES:
        chain = chain[:1] + chain[-(MAX_REFERENCES - 1) :]
    return parent, " ".join(chain) or None


def _quote(message: InboxMessage) -> str:
    text = (message.body_text or "").rstrip()
    if not text.strip():
        return ""
    when = (message.sent_at or message.received_at).astimezone(UTC)
    name, address = _one_line(message.from_name), _one_line(message.from_address)
    who = f"{name} <{address}>" if name and address else name or address or "Someone"
    lines = "\n".join(f"> {line}".rstrip() for line in text.splitlines())
    return f"On {when:%a, %d %b %Y at %H:%M} UTC, {who} wrote:\n{lines}"


def _message_id(own_address: str) -> str:
    domain = own_address.rpartition("@")[2]
    try:
        domain = domain.encode("idna").decode("ascii")
    except UnicodeError:
        domain = "localhost"
    return make_msgid(domain=domain)  # with a domain, so our own host name never shows


def build(
    message: InboxMessage,
    *,
    own_address: str,
    own_name: str | None,
    text: str,
    reply_all: bool,
    now: datetime,
) -> Reply:
    """A plain-text reply with the original quoted below it."""
    to, cc = recipients(message, own_address, reply_all=reply_all)
    msg = EmailMessage(policy=POLICY)
    msg["From"] = _address({"name": own_name, "address": own_address}) or own_address
    if to:
        msg["To"] = [a for c in to if (a := _address(c))]
    if cc:
        msg["Cc"] = [a for c in cc if (a := _address(c))]
    msg["Subject"] = subject(message.subject)
    msg["Date"] = format_datetime(now)
    msg["Message-ID"] = message_id = _message_id(own_address)
    parent, references = threading(message)
    if parent:
        msg["In-Reply-To"] = parent
    if references:
        msg["References"] = references
    reply = "\n".join(text.splitlines()).strip()
    quote = _quote(message)
    msg.set_content(f"{reply}\n\n{quote}\n" if quote else f"{reply}\n")
    return Reply(message_id, to, cc, msg.as_bytes())
