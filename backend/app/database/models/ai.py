"""AI reply summaries (master inbox): each organization's AI choice and its monthly usage."""

import uuid
from datetime import date

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    LargeBinary,
    String,
    UniqueConstraint,
    false,
    text,
)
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
    """One row per organization; no row means AI is off. The own key is encrypted
    (app/core/crypto.py) and never returned."""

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
    """Summaries made with the platform key, per calendar month (UTC)."""

    __tablename__ = "ai_usage"
    __table_args__ = (
        UniqueConstraint("organization_id", "month"),
        CheckConstraint("summaries >= 0", name="summaries_non_negative"),
    )

    month: Mapped[date]  # the first day of the month
    summaries: Mapped[int] = mapped_column(default=0, server_default=text("0"))
