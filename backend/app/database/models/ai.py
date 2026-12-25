"""AI: each organization's AI choice and its monthly usage, Inbox Fairy's own key, and the
saved explanations of domains and sending IPs."""

import uuid
from datetime import date, datetime
from ipaddress import IPv4Address, IPv6Address
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    LargeBinary,
    String,
    UniqueConstraint,
    false,
    func,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.models.base import (
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    str_enum,
)
from app.database.models.enums import AiMode, AiProvider


class AiSettings(UUIDPrimaryKeyMixin, TimestampMixin, TenantMixin, Base):
    """One row per organization; no row means AI is off. While enabled, each feature runs
    only when its own switch is on too. The own key is encrypted (app/core/crypto.py) and
    never returned."""

    __tablename__ = "ai_settings"
    __table_args__ = (
        UniqueConstraint("organization_id"),
        CheckConstraint(
            "mode <> 'own' OR (provider IS NOT NULL AND model IS NOT NULL"
            " AND api_key_encrypted IS NOT NULL)",
            name="own_key_complete",
        ),
    )

    enabled: Mapped[bool] = mapped_column(default=False, server_default=false())
    # What AI is used for while enabled: each feature sends the provider different data.
    reply_summaries: Mapped[bool] = mapped_column(default=True, server_default=true())
    insights: Mapped[bool] = mapped_column(default=False, server_default=false())  # explain, ask
    monthly_summary: Mapped[bool] = mapped_column(default=False, server_default=false())
    monthly_summary_sent_for: Mapped[date | None]  # the month (its 1st) last summarized
    mode: Mapped[AiMode] = mapped_column(
        str_enum(AiMode, "ai_mode"), default=AiMode.PLATFORM, server_default=AiMode.PLATFORM.value
    )
    # Own key only.
    provider: Mapped[AiProvider | None] = mapped_column(str_enum(AiProvider, "ai_provider"))
    model: Mapped[str | None] = mapped_column(String(100))
    api_key_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class PlatformAiSettings(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Inbox Fairy AI's provider, model and key, saved by a platform admin: they replace
    AI_PLATFORM_* from the environment. Platform-wide, one row at most; the key is
    encrypted and never returned."""

    __tablename__ = "platform_ai_settings"
    __table_args__ = (Index("uq_platform_ai_settings_one_row", text("(true)"), unique=True),)

    provider: Mapped[AiProvider] = mapped_column(str_enum(AiProvider, "ai_provider"))
    model: Mapped[str] = mapped_column(String(100))
    api_key_encrypted: Mapped[bytes] = mapped_column(LargeBinary)
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class AiUsage(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """AI answers made with the platform key, per calendar month (UTC): reply summaries,
    explanations and the rest share the plan's allowance."""

    __tablename__ = "ai_usage"
    __table_args__ = (
        UniqueConstraint("organization_id", "month"),
        CheckConstraint("summaries >= 0", name="summaries_non_negative"),
    )

    month: Mapped[date]  # the first day of the month
    summaries: Mapped[int] = mapped_column(default=0, server_default=text("0"))


class AiExplanation(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """The latest AI explanation of one domain or one sending IP, shared by the organization's
    members; a new one replaces it. Shown as plain text, marked as possibly inaccurate."""

    __tablename__ = "ai_explanations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "domain_id"],
            ["domains.organization_id", "domains.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("(domain_id IS NULL) <> (source_ip IS NULL)", name="one_subject"),
        Index(
            "uq_ai_explanations_domain",
            "organization_id",
            "domain_id",
            unique=True,
            postgresql_where=text("domain_id IS NOT NULL"),
        ),
        Index(
            "uq_ai_explanations_source",
            "organization_id",
            "source_ip",
            unique=True,
            postgresql_where=text("source_ip IS NOT NULL"),
        ),
    )

    domain_id: Mapped[uuid.UUID | None]
    source_ip: Mapped[IPv4Address | IPv6Address | None] = mapped_column(INET)
    content: Mapped[dict[str, Any]] = mapped_column(JSONB)  # the validated answer
    period_start: Mapped[date]  # the reports it read, UTC days
    period_end: Mapped[date]
    provider: Mapped[AiProvider] = mapped_column(str_enum(AiProvider, "ai_provider"))
    model: Mapped[str] = mapped_column(String(100))
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
