import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, String, UniqueConstraint, false, text, true
from sqlalchemy.orm import Mapped, mapped_column

from app.database.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, str_enum
from app.database.models.enums import MemberRole, OrganizationStatus


class Organization(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One SaaS customer (tenant)."""

    __tablename__ = "organizations"
    __table_args__ = (CheckConstraint("slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'", name="slug_format"),)

    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(63), unique=True)
    status: Mapped[OrganizationStatus] = mapped_column(
        str_enum(OrganizationStatus, "status"),
        default=OrganizationStatus.ACTIVE,
        server_default=OrganizationStatus.ACTIVE.value,
    )
    # Unlimited until then if the organization has never had a subscription
    # (billing_service.limits_for). Set by the database so every insert path gets it.
    trial_ends_at: Mapped[datetime] = mapped_column(
        server_default=text("now() + interval '14 days'")
    )
    trial_reminder_sent_at: Mapped[datetime | None]


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Login identity. Not tenant-owned: a user can belong to several organizations."""

    __tablename__ = "users"
    __table_args__ = (
        # Application normalizes (trim + lowercase) before storing; DB enforces it.
        CheckConstraint("email = lower(email)", name="email_lowercase"),
    )

    email: Mapped[str] = mapped_column(String(320), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    full_name: Mapped[str | None] = mapped_column(String(200))
    is_active: Mapped[bool] = mapped_column(default=True, server_default=true())
    email_verified_at: Mapped[datetime | None]
    # An IANA name ("Asia/Kolkata") to schedule mail in; None: their device's.
    time_zone: Mapped[str | None] = mapped_column(String(64))
    # Platform-wide operator access, crossing every tenant (app/api/deps.py PlatformAdmin).
    # Never settable through the API; only via the operator-only `app.cli` script.
    is_platform_admin: Mapped[bool] = mapped_column(default=False, server_default=false())


class OrganizationMember(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "organization_members"
    __table_args__ = (UniqueConstraint("organization_id", "user_id"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    role: Mapped[MemberRole] = mapped_column(str_enum(MemberRole, "role"))
