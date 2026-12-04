"""Trusted recipient extraction (plan §3 rule 2).

The `To:` header is written by the sender and is never used. The actual envelope
recipient is taken from a delivery header added by our own mail provider
(configured via IMAP_RECIPIENT_HEADER, e.g. Delivered-To or X-Original-To).

Receiving MTAs prepend headers, so the provider's header is the TOP-MOST instance;
any copies further down could have been forged by the sender and are ignored.
This is only safe if the provider always adds that header - verify it for your
provider before production (see DEVELOPMENT.md).
"""

from email.message import EmailMessage
from email.utils import parseaddr


def trusted_recipient(message: EmailMessage, header_name: str) -> str | None:
    values = message.get_all(header_name)
    if not values:
        return None
    _, address = parseaddr(str(values[0]))
    return address or None
