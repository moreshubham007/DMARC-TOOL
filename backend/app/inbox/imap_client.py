"""IMAP client for connected mailboxes.

- TLS only (port 993), to an address the SSRF guard checked (app/inbox/hosts.py). The
  certificate is still verified against the server's name.
- A sync is read-only: folders are opened with EXAMINE and bodies fetched with BODY.PEEK,
  so it never marks mail as read or changes anything else in the customer's mailbox. Only
  what someone does in the inbox writes to it (select, store, append).
"""

import base64
import binascii
import imaplib
import re
import socket
import ssl
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.core import crypto
from app.database.models import InboxAccount
from app.database.models.enums import InboxFolderRole, InboxProvider
from app.inbox import oauth
from app.inbox.hosts import IMAP_PORTS, connect_any, public_addresses

TIMEOUT_SECONDS = 30.0
# Larger messages are cut here: their headers and first parts are kept, the rest is not.
MAX_MESSAGE_BYTES = 2 * 1024 * 1024
# A SEARCH answer lists every matching UID on one line; the standard library stops at 1 MB.
imaplib._MAXLINE = 10_000_000  # type: ignore[attr-defined]


class ImapError(Exception):
    """A network or protocol failure. The message is safe to show the mailbox's users."""


class ImapAuthError(ImapError):
    """The server refused the sign-in: retrying won't help until someone reconnects."""


class ImapFolderError(ImapError):
    """One folder can't be opened (often it was just deleted); the others still sync."""


@dataclass(frozen=True)
class RemoteFolder:
    name: str  # as the server names it (modified UTF-7): what commands must use
    display_name: str
    role: InboxFolderRole


@dataclass(frozen=True)
class FolderStatus:
    uidvalidity: int
    uidnext: int
    highestmodseq: int | None  # None unless the server supports CONDSTORE


@dataclass(frozen=True)
class FetchedMessage:
    uid: int
    flags: frozenset[str]  # lower case, such as "\\seen"
    received_at: datetime | None  # INTERNALDATE
    size: int
    raw: bytes  # at most MAX_MESSAGE_BYTES; empty for a flags-only fetch


# --------------------------------------------------------------------------- folders

_SPECIAL_USE = {
    "\\sent": InboxFolderRole.SENT,
    "\\drafts": InboxFolderRole.DRAFTS,
    "\\trash": InboxFolderRole.TRASH,
    "\\junk": InboxFolderRole.JUNK,
    "\\archive": InboxFolderRole.ARCHIVE,
}
# Not real folders, or Gmail's views of mail kept in other folders (copying them would
# copy the same mail twice).
_SKIP = {"\\noselect", "\\nonexistent", "\\all", "\\flagged", "\\important"}
# For servers without SPECIAL-USE: common names of top-level folders.
_ROLE_NAMES = {
    **dict.fromkeys(["sent", "sent items", "sent mail", "sent messages"], InboxFolderRole.SENT),
    **dict.fromkeys(["drafts", "draft"], InboxFolderRole.DRAFTS),
    **dict.fromkeys(["trash", "deleted items", "deleted messages", "bin"], InboxFolderRole.TRASH),
    **dict.fromkeys(
        ["junk", "spam", "junk e-mail", "junk email", "bulk mail"], InboxFolderRole.JUNK
    ),
    **dict.fromkeys(["archive", "archives"], InboxFolderRole.ARCHIVE),
}
_HIDDEN_PREFIXES = ("[Gmail]/", "[Google Mail]/")
_LIST_RE = re.compile(rb'^\((?P<attrs>[^)]*)\) (?P<delim>"(?:[^"\\]|\\.)*"|NIL) ?(?P<name>.*)$')


def decode_mutf7(name: str) -> str:
    """IMAP's modified UTF-7 (RFC 3501 5.1.3) to text: "Entw&APw-rfe" -> "Entwürfe"."""

    def decode(match: re.Match[str]) -> str:
        chunk = match.group(1)
        if not chunk:
            return "&"
        padded = chunk.replace(",", "/") + "=" * (-len(chunk) % 4)
        return base64.b64decode(padded).decode("utf-16-be")

    try:
        return re.sub(r"&([^-]*)-", decode, name)
    except (binascii.Error, UnicodeDecodeError):
        return name


def quote(name: str) -> str:
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _unquote(value: bytes) -> bytes:
    if len(value) >= 2 and value.startswith(b'"') and value.endswith(b'"'):
        return re.sub(rb"\\(.)", rb"\1", value[1:-1])
    return value


def _folder(name: str, delimiter: str, attrs: set[str]) -> RemoteFolder:
    if name.upper() == "INBOX":
        return RemoteFolder(name, "Inbox", InboxFolderRole.INBOX)
    display = decode_mutf7(name)
    prefixes = (f"INBOX{delimiter}", *_HIDDEN_PREFIXES) if delimiter else _HIDDEN_PREFIXES
    for prefix in prefixes:
        if display.upper().startswith(prefix.upper()):
            display = display[len(prefix) :]
            break
    if delimiter and delimiter != "/":
        display = display.replace(delimiter, "/")
    role = next((role for attr, role in _SPECIAL_USE.items() if attr in attrs), None)
    if role is None and "/" not in display:
        role = _ROLE_NAMES.get(display.lower())
    return RemoteFolder(name, display, role or InboxFolderRole.OTHER)


def parse_list(lines: list[Any]) -> list[RemoteFolder]:
    """Parse LIST responses, skipping what can't be opened or only mirrors other folders."""
    folders = []
    for line in lines:
        if isinstance(line, tuple):  # the name came as a literal
            match, raw_name = _LIST_RE.match(line[0]), line[1]
        elif isinstance(line, bytes) and line:
            match = _LIST_RE.match(line)
            raw_name = _unquote(match.group("name").strip()) if match else b""
        else:
            continue
        if match is None or not raw_name:
            continue
        attrs = {a.lower() for a in match.group("attrs").decode("ascii", "replace").split()}
        if attrs & _SKIP:
            continue
        try:
            name = raw_name.decode("ascii")  # 8-bit names break the protocol: skip them
        except UnicodeDecodeError:
            continue
        delim = match.group("delim")
        delimiter = "" if delim == b"NIL" else _unquote(delim).decode("ascii", "replace")
        folders.append(_folder(name, delimiter, attrs))
    return folders


# --------------------------------------------------------------------------- messages

_FETCH_START = re.compile(rb"^\d+ \(")
_UID = re.compile(rb"\bUID (\d+)")
_FLAGS = re.compile(rb"\bFLAGS \(([^)]*)\)")
_INTERNALDATE = re.compile(rb'\bINTERNALDATE "([^"]+)"')
_SIZE = re.compile(rb"\bRFC822\.SIZE (\d+)")
_BODY_LITERAL = re.compile(rb"BODY\[\](?:<\d+>)? ?\{\d+\}$")  # GreenMail: no space


def _responses(data: list[Any]) -> list[tuple[bytes, bytes | None]]:
    """Group imaplib's FETCH data per message: (the items as text, the body literal).

    imaplib gives each literal as (text before it, literal), followed by the text after it.
    """
    grouped: list[tuple[bytearray, list[bytes]]] = []
    for item in data:
        head = item[0] if isinstance(item, tuple) else item
        if not isinstance(head, bytes):
            continue
        if not grouped or _FETCH_START.match(head):
            grouped.append((bytearray(), []))
        text, body = grouped[-1]
        text += head
        if isinstance(item, tuple) and _BODY_LITERAL.search(head):
            body.append(item[1])
    return [(bytes(text), body[0] if body else None) for text, body in grouped]


def _internaldate(text: bytes) -> datetime | None:
    match = _INTERNALDATE.search(text)
    if match is None:
        return None
    try:
        return datetime.strptime(match.group(1).decode().strip(), "%d-%b-%Y %H:%M:%S %z")
    except ValueError:
        return None


def parse_fetch(data: list[Any]) -> list[FetchedMessage]:
    messages = []
    for text, body in _responses(data):
        uid = _UID.search(text)
        if uid is None:
            continue  # an unsolicited update about another message
        flags = _FLAGS.search(text)
        size = _SIZE.search(text)
        messages.append(
            FetchedMessage(
                uid=int(uid.group(1)),
                flags=frozenset(
                    f.decode("ascii", "replace").lower() for f in flags.group(1).split()
                )
                if flags
                else frozenset(),
                received_at=_internaldate(text),
                size=int(size.group(1)) if size else len(body or b""),
                raw=body or b"",
            )
        )
    return messages


# --------------------------------------------------------------------------- client


def reason(error: object) -> str:
    """A server's or the network's explanation, as short readable text."""
    text = str(error) or type(error).__name__
    if text[:2] in ("b'", 'b"') and text[-1:] in ("'", '"'):
        text = text[2:-1]  # imaplib puts the server's bytes in its errors
    return " ".join(text.split())[:200]


def _logout(conn: imaplib.IMAP4) -> None:
    try:
        conn.logout()
    except (imaplib.IMAP4.error, OSError):
        pass


class _PinnedIMAP4_SSL(imaplib.IMAP4_SSL):
    """Connects to a checked address; TLS still verifies the certificate for `host`."""

    def __init__(self, host: str, addresses: list[str], port: int, context: ssl.SSLContext) -> None:
        self._addresses, self._context = addresses, context
        super().__init__(host, port, ssl_context=context, timeout=TIMEOUT_SECONDS)

    def _create_socket(self, timeout: float | None) -> socket.socket:
        sock = connect_any(self._addresses, self.port, timeout)
        return self._context.wrap_socket(sock, server_hostname=self.host)


class ImapClient:
    def __init__(self, conn: imaplib.IMAP4) -> None:
        self._conn = conn
        typ, data = conn.capability()  # again after login: servers add capabilities then
        words = b" ".join(d for d in data if isinstance(d, bytes)).upper().split()
        self.condstore = typ == "OK" and b"CONDSTORE" in words

    @classmethod
    def open(
        cls,
        host: str,
        addresses: list[str],
        port: int,
        *,
        username: str,
        password: str | None = None,
        access_token: str | None = None,
        context: ssl.SSLContext | None = None,
    ) -> "ImapClient":
        """Sign in with a password, or with an OAuth access token (XOAUTH2)."""
        try:
            conn = _PinnedIMAP4_SSL(host, addresses, port, context or ssl.create_default_context())
        except (OSError, imaplib.IMAP4.error) as exc:
            raise ImapError(f"Couldn't connect to {host}: {reason(exc)}") from exc
        try:
            if access_token is None:
                conn.login(username, password or "")
            else:
                sasl = f"user={username}\x01auth=Bearer {access_token}\x01\x01".encode()
                # A failed sign-in comes back as a challenge, answered with an empty line.
                conn.authenticate("XOAUTH2", lambda challenge: b"" if challenge else sasl)
        except imaplib.IMAP4.abort as exc:
            _logout(conn)
            raise ImapError(f"{host} closed the connection: {reason(exc)}") from exc
        except imaplib.IMAP4.error as exc:
            _logout(conn)
            hint = (
                "Check the username and the app password."
                if access_token is None
                else "Reconnect the mailbox."
            )
            raise ImapAuthError(f"{host} refused the sign-in ({reason(exc)}). {hint}") from exc
        except UnicodeEncodeError as exc:
            _logout(conn)
            raise ImapAuthError(
                "Use an app password: this one has characters IMAP can't send."
            ) from exc
        except OSError as exc:
            _logout(conn)
            raise ImapError(f"Lost the connection to {host}: {reason(exc)}") from exc
        try:
            return cls(conn)
        except (imaplib.IMAP4.error, OSError) as exc:
            _logout(conn)
            raise ImapError(f"Lost the connection to {host}: {reason(exc)}") from exc

    def _ok(self, typ: str, data: list[Any], what: str) -> None:
        if typ != "OK":
            raise ImapError(f"The mail server refused {what}: {reason(data[-1] if data else '')}")

    def _code(self, name: str) -> int | None:
        _, data = self._conn.response(name)
        try:
            return int(data[-1]) if data and data[-1] is not None else None
        except ValueError:
            return None

    def list_folders(self) -> list[RemoteFolder]:
        typ, data = self._conn.list()
        self._ok(typ, data, "to list the folders")
        return parse_list(data)

    def examine(self, name: str) -> FolderStatus:
        """Open a folder read-only."""
        return self._open(name, readonly=True)

    def select(self, name: str) -> FolderStatus:
        """Open a folder read-write, to change flags."""
        return self._open(name, readonly=False)

    def _open(self, name: str, *, readonly: bool) -> FolderStatus:
        typ, data = self._conn.select(
            quote(name) + (" (CONDSTORE)" if self.condstore else ""), readonly=readonly
        )
        if typ != "OK":
            raise ImapFolderError(f"Couldn't open {name}: {reason(data[-1] if data else '')}")
        uidvalidity, uidnext = self._code("UIDVALIDITY"), self._code("UIDNEXT")
        if uidvalidity is None:
            raise ImapFolderError(f"{name} has no UIDVALIDITY, so it can't be copied.")
        if uidnext is None:  # rare: the server left it out
            uids = self.search("ALL")
            uidnext = uids[-1] + 1 if uids else 1
        return FolderStatus(uidvalidity, uidnext, self._code("HIGHESTMODSEQ"))

    def search(self, criteria: str) -> list[int]:
        """UIDs in the open folder matching an IMAP search, in ascending order."""
        typ, data = self._conn.uid("SEARCH", criteria)
        self._ok(typ, data, "a search")
        return sorted(
            {
                int(t)
                for line in data
                if isinstance(line, bytes)
                for t in line.split()
                if t.isdigit()
            }
        )

    def fetch(self, uids: list[int], limit: int = MAX_MESSAGE_BYTES) -> list[FetchedMessage]:
        """The messages, cut after `limit` bytes. Never marks them as read."""
        typ, data = self._conn.uid(
            "FETCH",
            ",".join(map(str, uids)),
            f"(UID FLAGS INTERNALDATE RFC822.SIZE BODY.PEEK[]<0.{limit}>)",
        )
        self._ok(typ, data, "to send messages")
        wanted = set(uids)
        return [m for m in parse_fetch(data) if m.uid in wanted]

    def flags(self, uid_set: str, changed_since: int | None = None) -> dict[int, frozenset[str]]:
        """Flags of the messages in `uid_set` ("1:*"), or only those changed since a MODSEQ."""
        args = [uid_set, "(UID FLAGS)"]
        if changed_since is not None:
            args.append(f"(CHANGEDSINCE {changed_since})")
        typ, data = self._conn.uid("FETCH", *args)
        self._ok(typ, data, "to send flags")
        return {m.uid: m.flags for m in parse_fetch(data)}

    def store(self, uid: int, flag: str, on: bool) -> None:
        """Set or clear one flag (such as \\Seen) in the folder opened with select()."""
        typ, data = self._conn.uid(
            "STORE", str(uid), "+FLAGS.SILENT" if on else "-FLAGS.SILENT", f"({flag})"
        )
        self._ok(typ, data, "to change a flag")

    def append(self, name: str, raw: bytes) -> None:
        """Save a message we sent into a folder, marked as read."""
        typ, data = self._conn.append(
            quote(name), "(\\Seen)", imaplib.Time2Internaldate(time.time()), raw
        )
        self._ok(typ, data, "to save the message")

    def close(self) -> None:
        _logout(self._conn)


def open_mailbox(account: InboxAccount) -> ImapClient:
    """Sign in to a connected mailbox. The server's addresses are checked on every connection."""
    host, addresses = public_addresses(account.imap_host, account.imap_port, IMAP_PORTS)
    if account.provider == InboxProvider.IMAP:
        password = crypto.decrypt(account.credentials_encrypted)
        return ImapClient.open(
            host, addresses, account.imap_port, username=account.username, password=password
        )
    try:
        token = oauth.access_token(account)
    except oauth.OAuthGrantError as exc:
        raise ImapAuthError(f"{exc} Reconnect the mailbox.") from exc
    except oauth.OAuthError as exc:
        raise ImapError(str(exc)) from exc
    try:
        return ImapClient.open(
            host, addresses, account.imap_port, username=account.username, access_token=token
        )
    except ImapAuthError as exc:
        if account.provider != InboxProvider.MICROSOFT:
            raise
        # Microsoft 365 admins can turn IMAP off for a mailbox: signing in again won't help.
        raise ImapAuthError(
            f"{exc} If that doesn't help, ask your Microsoft 365 admin to turn on IMAP for "
            "this mailbox."
        ) from exc
