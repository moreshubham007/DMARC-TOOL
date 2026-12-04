"""Sessions, single-use user tokens and organization invitations.

Every secret (session token, verification/reset/invitation token) is stored only as
a hex SHA-256 hash; the raw value exists only in the cookie or email link.
"""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.database.models.base import (
    Base,
    CreatedAtMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    str_enum,
)
from app.database.models.enums import MemberRole, UserTokenPurpose

_HEX64 = "~ '^[0-9a-f]{64}$'"


class UserSession(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Server-side browser session. Not tenant-owned (one user, many organizations)."""

    __tablename__ = "user_sessions"
    __table_args__ = (
        CheckConstraint(f"token_hash {_HEX64}", name="token_hash_format"),
        Index("ix_user_sessions_user_id", "user_id"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # Selected organization; membership is re-checked on every request.
    current_organization_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL")
    )
    last_seen_at: Mapped[datetime]
    expires_at: Mapped[datetime]  # absolute maximum lifetime
    revoked_at: Mapped[datetime | None]


class UserToken(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Single-use email verification / password reset token."""

    __tablename__ = "user_tokens"
    __table_args__ = (
        CheckConstraint(f"token_hash {_HEX64}", name="token_hash_format"),
        Index("ix_user_tokens_user_id_purpose", "user_id", "purpose"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    purpose: Mapped[UserTokenPurpose] = mapped_column(str_enum(UserTokenPurpose, "purpose"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]


class OrganizationInvitation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "organization_invitations"
    __table_args__ = (
        CheckConstraint(f"token_hash {_HEX64}", name="token_hash_format"),
        CheckConstraint("email = lower(email)", name="email_lowercase"),
        # One open invitation per email per organization.
        Index(
            "uq_organization_invitations_one_open_per_email",
            "organization_id",
            "email",
            unique=True,
            postgresql_where=text("accepted_at IS NULL AND revoked_at IS NULL"),
        ),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT")
    )
    email: Mapped[str] = mapped_column(String(320))
    role: Mapped[MemberRole] = mapped_column(str_enum(MemberRole, "role"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    invited_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    expires_at: Mapped[datetime]
    accepted_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]
