"""Extract candidate report attachments from an untrusted email.

Nothing here executes, renders or writes content; payloads are returned as bytes
for validation by `safety.validate_attachment`.
"""

import re
from dataclasses import dataclass
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser

# Content types reporters use for aggregate reports (RFC 7489 §7.2.1.1 plus common variants)
# and for SMTP TLS reports (RFC 8460 §5.3).
REPORT_CONTENT_TYPES = frozenset(
    {
        "application/tlsrpt+gzip",
        "application/tlsrpt+json",
        "application/zip",
        "application/x-zip-compressed",
        "application/gzip",
        "application/x-gzip",
        "application/xml",
        "text/xml",
        "application/octet-stream",
    }
)
_UNSAFE_FILENAME_CHARS = re.compile(r"[^A-Za-z0-9._!+-]")


@dataclass(frozen=True)
class RawAttachment:
    filename: str | None
    content_type: str
    payload: bytes


@dataclass(frozen=True)
class Extraction:
    attachments: list[RawAttachment]
    skipped: int  # candidates beyond the per-email limit


def parse_message(raw: bytes) -> EmailMessage:
    message = BytesParser(policy=policy.default).parsebytes(raw)
    if not isinstance(message, EmailMessage):  # always true with policy.default
        raise TypeError("unexpected message type")
    return message


def sanitize_filename(name: str | None) -> str | None:
    """Display-only filename: no path components, control or shell characters."""
    if not name:
        return None
    base = re.split(r"[\\/]", name)[-1]
    cleaned = _UNSAFE_FILENAME_CHARS.sub("_", base).strip("._")
    return cleaned[:255] or None


def extract_attachments(message: EmailMessage, max_count: int) -> Extraction:
    found: list[RawAttachment] = []
    skipped = 0
    for part in message.walk():
        if part.is_multipart():
            continue
        content_type = part.get_content_type()
        filename = part.get_filename()
        if content_type not in REPORT_CONTENT_TYPES and not filename:
            continue  # ordinary text/html body parts
        if content_type.startswith("text/") and content_type != "text/xml" and not filename:
            continue
        payload = part.get_payload(decode=True)
        if not isinstance(payload, bytes) or not payload:
            continue
        if len(found) >= max_count:
            skipped += 1
            continue
        found.append(RawAttachment(sanitize_filename(filename), content_type, payload))
    return Extraction(found, skipped)
