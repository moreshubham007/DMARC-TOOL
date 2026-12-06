"""Support chat: a customer's request (REQ-n) or case (CASE-n) and its messages.

Messages go to the support team by email; their email replies come back in as
messages (app/services/support_service.py). Platform-wide like announcements: the user
and organization links are for context and are set NULL if either is deleted, so the
support history survives. requester_email keeps who asked.
"""

import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, Identity, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database.models.base import (
    Base,
    CreatedAtMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    str_enum,
)
from app.database.models.enums import SupportAuthor, SupportKind, SupportStatus, SupportTopic


class SupportTicket(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "support_tickets"

    number: Mapped[int] = mapped_column(Identity(start=1001), unique=True)
    kind: Mapped[SupportKind] = mapped_column(str_enum(SupportKind, "kind"))
    topic: Mapped[SupportTopic] = mapped_column(str_enum(SupportTopic, "topic"))
    status: Mapped[SupportStatus] = mapped_column(str_enum(SupportStatus, "status"))
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL")
    )
    requester_email: Mapped[str] = mapped_column(String(320))
    # While WAITING: when the reply is due. NULL otherwise.
    reply_due_at: Mapped[datetime | None]
    # Set when the overdue reminder went out for the current wait; cleared on a new wait.
    reminder_sent_at: Mapped[datetime | None]


class SupportMessage(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "support_messages"

    ticket_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("support_tickets.id", ondelete="CASCADE"), index=True
    )
    author: Mapped[SupportAuthor] = mapped_column(str_enum(SupportAuthor, "author"))
    body: Mapped[str] = mapped_column(Text)  # plain text; never rendered as HTML
    # Message-ID of the email a support reply came from, so reading it twice adds it once.
    email_message_id: Mapped[str | None] = mapped_column(String(998), unique=True)
