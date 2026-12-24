"""Turns a fetched message into what the inbox stores: headers, text, safe HTML, attachments.

Mail is untrusted input. Parsing never raises: what the standard library can't read is
left out, and the message is still stored with the rest.
"""

import email
import logging
import re
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email import policy
from email.message import EmailMessage, MIMEPart
from email.utils import getaddresses
from html.parser import HTMLParser
from typing import Any

import nh3

logger = logging.getLogger(__name__)

BODY_LIMIT = 256 * 1024  # characters kept of the text, and of the HTML
SNIPPET_LENGTH = 300
MAX_ADDRESSES = 100
MAX_ATTACHMENTS = 100
MAX_DEPTH = 20  # MIME nesting; deeper parts are ignored

# What email HTML may keep. Scripts, styles, event handlers, forms, frames and javascript:
# URLs go. The reading pane shows the result in a sandboxed frame besides.
_TAGS = nh3.ALLOWED_TAGS | {"font", "big"}
_ATTRIBUTES = {
    "*": {
        "align",
        "bgcolor",
        "border",
        "cellpadding",
        "cellspacing",
        "color",
        "colspan",
        "dir",
        "height",
        "lang",
        "rowspan",
        "style",
        "title",
        "valign",
        "width",
    },
    "a": {"href", "name"},
    "img": {"src", "alt"},
    "font": {"face", "size"},
    "ol": {"start", "type"},
}
_URL_SCHEMES = {"http", "https", "mailto", "tel", "cid"}
MESSAGE_ID = re.compile(r"<[^<>\s]+>")  # as Message-ID, In-Reply-To and References write one
_CLEAN_CONTENT = {"script", "style", "title"}
_BLOCKS = {"br", "p", "div", "tr", "li", "table", "blockquote", "hr", "pre"} | {
    f"h{n}" for n in range(1, 7)
}


@dataclass
class ParsedMessage:
    message_id: str | None = None
    in_reply_to: str | None = None
    references: str | None = None
    from_name: str | None = None
    from_address: str | None = None
    to: list[dict[str, str | None]] = field(default_factory=list)
    cc: list[dict[str, str | None]] = field(default_factory=list)
    reply_to: list[dict[str, str | None]] = field(default_factory=list)
    subject: str | None = None
    sent_at: datetime | None = None
    snippet: str = ""
    body_text: str | None = None
    body_html: str | None = None
    attachments: list[dict[str, Any]] = field(default_factory=list)

    @property
    def thread_key(self) -> str | None:
        """The conversation it belongs to: the first message it refers to, or its own.

        shortcut: a reply naming only its parent (In-Reply-To, no References) joins the
        conversation only when that parent started it; following parents up would join all.
        """
        for header in (self.references, self.in_reply_to, self.message_id):
            if found := MESSAGE_ID.search(header or ""):
                return found.group()[:998]
        return None


def _clean(text: str) -> str:
    return text.replace("\x00", "")  # PostgreSQL text can't hold NUL


def _raw(msg: EmailMessage, name: str) -> list[str]:
    return [str(value) for key, value in msg.raw_items() if key.lower() == name]


def _header(msg: EmailMessage, name: str, limit: int) -> str | None:
    try:
        value = msg[name]
        text = None if value is None else str(value)
    except Exception:  # the standard library's header parser fails on some broken mail
        text = next(iter(_raw(msg, name)), None)
    if text is None:
        return None
    return " ".join(_clean(text).split())[:limit] or None


def _addresses(msg: EmailMessage, name: str) -> list[dict[str, str | None]]:
    try:
        header = msg[name]
        pairs = [] if header is None else [(a.display_name, a.addr_spec) for a in header.addresses]
    except Exception:  # see _header
        pairs = getaddresses(_raw(msg, name))
    found: list[dict[str, str | None]] = []
    for display, address in pairs:
        address = _clean(address).strip()
        if "@" in address:
            found.append({"name": _clean(display).strip()[:300] or None, "address": address[:320]})
        if len(found) == MAX_ADDRESSES:
            break
    return found


def _date(msg: EmailMessage) -> datetime | None:
    try:
        header = msg["date"]
        value = getattr(header, "datetime", None)
    except Exception:  # see _header
        return None
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _decode(part: MIMEPart) -> str:
    payload = part.get_payload(decode=True)
    if not isinstance(payload, bytes):
        return ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return _clean(payload.decode(charset, errors="replace"))
    except LookupError:  # a charset Python doesn't know
        return _clean(payload.decode("utf-8", errors="replace"))


def _images_from(schemes: Collection[str]) -> Callable[[str, str, str], str | None]:
    """An nh3 attribute filter: an <img> keeps its src only when it uses one of `schemes`."""

    def keep(tag: str, attribute: str, value: str) -> str | None:
        scheme = value.partition(":")[0].strip().lower()
        return None if tag == "img" and attribute == "src" and scheme not in schemes else value

    return keep


def sanitize_html(html: str, *, images: Collection[str] | None = None) -> str:
    """Safe HTML. `images`: the only URL schemes an <img> may load from (others lose their
    src); by default those of mail as received, web and inline (cid:) images."""

    def clean(value: str) -> str:
        return nh3.clean(
            value,
            tags=_TAGS,
            clean_content_tags=_CLEAN_CONTENT,
            attributes=_ATTRIBUTES,
            attribute_filter=None if images is None else _images_from(images),
            url_schemes=_URL_SCHEMES,
        )

    safe = clean(html[: BODY_LIMIT * 4])
    # Cut to size, then clean again so the cut can't leave a half-written tag behind.
    return clean(safe[:BODY_LIMIT]) if len(safe) > BODY_LIMIT else safe


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def html_to_text(html: str) -> str:
    """Readable text of (already sanitized) HTML, for search and the snippet."""
    extractor = _TextExtractor()
    extractor.feed(html)
    extractor.close()
    lines = (" ".join(line.split()) for line in "".join(extractor.parts).splitlines())
    return "\n".join(line for line in lines if line)


def _is_container(part: MIMEPart) -> bool:
    """A multipart to number the parts of; a forwarded message counts as one file."""
    return part.is_multipart() and part.get_content_type() != "message/rfc822"


def find_attachment(raw: bytes, number: str) -> tuple[bytes, str | None, str] | None:
    """The decoded content, file name and type of the part `_attachments` numbered so."""
    node: MIMEPart = email.message_from_bytes(raw, policy=policy.default)
    if not _is_container(node):
        if number != "1":
            return None
    else:
        for index in number.split("."):
            if not (index.isdigit() and _is_container(node)):
                return None
            children = list(node.iter_parts())
            if not 1 <= int(index) <= len(children):
                return None
            node = children[int(index) - 1]
        if _is_container(node):
            return None
    if node.get_content_type() == "message/rfc822":
        inner = node.get_payload(0)
        data = inner.as_bytes(policy=policy.compat32) if isinstance(inner, MIMEPart) else b""
    else:
        payload = node.get_payload(decode=True)
        data = payload if isinstance(payload, bytes) else b""
    filename = node.get_filename()
    return data, _clean(filename)[:255] if filename else None, node.get_content_type()


def _attachments(msg: EmailMessage, bodies: set[int]) -> list[dict[str, Any]]:
    """Every attachment, with its IMAP part number so it can be downloaded later."""
    found: list[dict[str, Any]] = []

    def walk(part: MIMEPart, number: str, depth: int) -> None:
        if depth > MAX_DEPTH or len(found) >= MAX_ATTACHMENTS:
            return
        content_type = part.get_content_type()
        if _is_container(part):
            for index, child in enumerate(part.iter_parts(), 1):
                walk(child, f"{number}.{index}" if number else str(index), depth + 1)
            return
        filename = part.get_filename()
        is_file = (
            filename
            or part.get_content_disposition() == "attachment"
            or part.get_content_maintype() != "text"
        )
        if id(part) in bodies or not is_file:
            return
        payload = part.get_payload(decode=True)
        item: dict[str, Any] = {
            "part": number or "1",
            "filename": _clean(filename)[:255] if filename else None,
            "content_type": content_type,
            "size": len(payload) if isinstance(payload, bytes) else None,
        }
        if content_id := part.get("content-id"):
            item["content_id"] = _clean(str(content_id)).strip().strip("<>")[:255]
        found.append(item)

    walk(msg, "", 0)
    return found


def _read_body(msg: EmailMessage, parsed: ParsedMessage) -> None:
    text_part = msg.get_body(preferencelist=("plain",))
    html_part = msg.get_body(preferencelist=("html",))
    text = _decode(text_part) if text_part is not None else None
    if html_part is not None and (html := _decode(html_part)):
        parsed.body_html = sanitize_html(html)
    if not text and parsed.body_html:
        text = html_to_text(parsed.body_html)
    if text:
        parsed.body_text = text[:BODY_LIMIT]
        parsed.snippet = " ".join(text[: SNIPPET_LENGTH * 4].split())[:SNIPPET_LENGTH]
    parsed.attachments = _attachments(msg, {id(text_part), id(html_part)})


def parse_message(raw: bytes) -> ParsedMessage:
    msg = email.message_from_bytes(raw, policy=policy.default)
    sender = _addresses(msg, "from")
    parsed = ParsedMessage(
        message_id=_header(msg, "message-id", 998),
        in_reply_to=_header(msg, "in-reply-to", 998),
        references=_header(msg, "references", 20_000),
        from_name=sender[0]["name"] if sender else None,
        from_address=sender[0]["address"] if sender else None,
        to=_addresses(msg, "to"),
        cc=_addresses(msg, "cc"),
        reply_to=_addresses(msg, "reply-to"),
        subject=_header(msg, "subject", 2_000),
        sent_at=_date(msg),
    )
    try:
        _read_body(msg, parsed)
    except Exception:  # broken MIME: keep the headers and whatever was read
        logger.debug("Could not read a message body", exc_info=True)
    return parsed
