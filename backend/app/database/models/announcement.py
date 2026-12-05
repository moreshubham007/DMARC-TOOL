"""Updates a platform admin posts to users ("Updates" in the UI), and who acknowledged them.

Platform-wide like plans: no organization_id. An update goes to every active, verified
user whose account existed when it was posted; someone who signs up later does not
inherit the backlog. A user acknowledges it once; the row's created_at is when.
"""

import uuid

from sqlalchemy import ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database.models.base import (
    Base,
    CreatedAtMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    str_enum,
)
from app.database.models.enums import AnnouncementKind


class Announcement(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "announcements"

    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)  # plain text; the frontend never renders it as HTML
    kind: Mapped[AnnouncementKind] = mapped_column(str_enum(AnnouncementKind, "kind"))


class AnnouncementAcknowledgement(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "announcement_acknowledgements"
    __table_args__ = (UniqueConstraint("announcement_id", "user_id"),)

    announcement_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("announcements.id", ondelete="CASCADE")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
