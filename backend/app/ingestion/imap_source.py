"""IMAP over TLS (port 993, certificate verified). Plain-text IMAP is not supported.

Processed messages are flagged \\Seen; unprocessed ones are found with UID SEARCH UNSEEN.
Bodies are fetched with BODY.PEEK[] so fetching alone never marks a message processed.
The mailbox must therefore be dedicated to reports (nobody reads it in a mail client).
"""

import imaplib
import re
import ssl

from app.ingestion.source import MessageRef

_SIZE_RE = re.compile(rb"UID (\d+)[^)]*?RFC822\.SIZE (\d+)|RFC822\.SIZE (\d+)[^)]*?UID (\d+)")


class ImapError(Exception):
    pass


def parse_size_response(lines: list[bytes | tuple[bytes, bytes] | None]) -> dict[int, int]:
    """Parse `UID FETCH ... (RFC822.SIZE)` responses into {uid: size}."""
    sizes: dict[int, int] = {}
    for line in lines:
        raw = line[0] if isinstance(line, tuple) else line
        if not raw:
            continue
        match = _SIZE_RE.search(raw)
        if match:
            if match.group(1):
                sizes[int(match.group(1))] = int(match.group(2))
            else:
                sizes[int(match.group(4))] = int(match.group(3))
    return sizes


class ImapMailSource:
    def __init__(
        self,
        *,
        host: str,
        port: int,
        username: str,
        password: str,
        folder: str = "INBOX",
        timeout_seconds: float = 60.0,
    ) -> None:
        if not host or not username or not password:
            raise ImapError("IMAP host, username and password must be configured")
        self.folder = folder
        self._host, self._port = host, port
        self._username, self._password = username, password
        self._timeout = timeout_seconds
        self._conn: imaplib.IMAP4_SSL | None = None

    def _require(self) -> imaplib.IMAP4_SSL:
        if self._conn is None:
            raise ImapError("not connected")
        return self._conn

    @staticmethod
    def _ok(typ: str, what: str) -> None:
        if typ != "OK":
            raise ImapError(f"IMAP {what} failed")

    def open(self) -> int:
        context = ssl.create_default_context()  # verifies certificate and hostname
        self._conn = imaplib.IMAP4_SSL(
            self._host, self._port, ssl_context=context, timeout=self._timeout
        )
        login_status, _ = self._conn.login(self._username, self._password)
        self._ok(login_status, "login")
        select_status, _ = self._conn.select(f'"{self.folder}"', readonly=False)
        self._ok(select_status, "select")
        _, data = self._conn.response("UIDVALIDITY")
        if not data or data[0] is None:
            raise ImapError("server did not report UIDVALIDITY")
        return int(data[0])

    def list_pending(self, limit: int) -> list[MessageRef]:
        conn = self._require()
        typ, data = conn.uid("SEARCH", "UNSEEN")
        self._ok(typ, "search")
        uids = sorted(int(u) for u in (data[0] or b"").split())[:limit]
        if not uids:
            return []
        typ, data = conn.uid("FETCH", ",".join(map(str, uids)), "(UID RFC822.SIZE)")
        self._ok(typ, "fetch sizes")
        sizes = parse_size_response(data)
        return [MessageRef(uid, sizes[uid]) for uid in uids if uid in sizes]

    def fetch(self, uid: int) -> bytes:
        typ, data = self._require().uid("FETCH", str(uid), "(BODY.PEEK[])")
        self._ok(typ, "fetch")
        for part in data:
            if isinstance(part, tuple) and isinstance(part[1], bytes):
                return part[1]
        raise ImapError("message body missing from FETCH response")

    def mark_processed(self, uid: int) -> None:
        typ, _ = self._require().uid("STORE", str(uid), "+FLAGS.SILENT", r"(\Seen)")
        self._ok(typ, "store")

    def close(self) -> None:
        if self._conn is None:
            return
        try:
            self._conn.close()
            self._conn.logout()
        except (imaplib.IMAP4.error, OSError):
            pass
        finally:
            self._conn = None
