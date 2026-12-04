"""Ingestion source interface (plan §7.4).

IMAP polling is the v1 implementation. An inbound-email webhook (e.g. Amazon SES)
can later implement the same protocol without changing the collector.
"""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class MessageRef:
    uid: int
    size: int  # bytes, as reported by the server (checked before fetching)


class MailSource(Protocol):
    folder: str

    def open(self) -> int:
        """Connect and select the folder. Returns UIDVALIDITY."""
        ...

    def list_pending(self, limit: int) -> list[MessageRef]:
        """Messages not yet marked processed, oldest first."""
        ...

    def fetch(self, uid: int) -> bytes:
        """Full raw RFC 5322 message, without changing its flags."""
        ...

    def mark_processed(self, uid: int) -> None:
        """Called only after the ingestion outcome is durably committed."""
        ...

    def close(self) -> None: ...
