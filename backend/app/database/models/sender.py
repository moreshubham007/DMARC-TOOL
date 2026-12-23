from datetime import datetime
from ipaddress import IPv4Address, IPv6Address

from sqlalchemy import Index, String
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.orm import Mapped, mapped_column

from app.database.models.base import Base, UUIDPrimaryKeyMixin


class SenderName(UUIDPrimaryKeyMixin, Base):
    """Who sends from a source IP, from its reverse DNS (app/services/sender_names.py).

    Shared by every tenant: it describes a public IP, not anyone's mail. A row is added
    with looked_up_at NULL when an IP first appears in a report, and named later.
    """

    __tablename__ = "sender_names"
    __table_args__ = (Index("ix_sender_names_looked_up_at", "looked_up_at"),)

    ip: Mapped[IPv4Address | IPv6Address] = mapped_column(INET, unique=True)
    hostname: Mapped[str | None] = mapped_column(String(253))  # forward-confirmed PTR only
    name: Mapped[str | None] = mapped_column(String(255))  # "Twilio SendGrid", or base domain
    category: Mapped[str | None] = mapped_column(String(64))  # "Marketing", "ISP", ...
    looked_up_at: Mapped[datetime | None]
