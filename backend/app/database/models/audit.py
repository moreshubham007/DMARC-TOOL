import uuid
from typing import Any

from sqlalchemy import ForeignKey, Index, String, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.models.base import Base, CreatedAtMixin, UUIDPrimaryKeyMixin


class AuditLog(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Append-only record of security-relevant actions.

    organization_id is NULL for account-level events (e.g. login) that are not
    tied to one tenant, OR because the organization a row once referred to was
    later deleted by a platform admin (app/services/platform_admin_service.py).
    actor_user_id is NULL for system actions, or because that user was later
    deleted. Both FKs are ON DELETE SET NULL rather than RESTRICT: a deletion
    there must never be blocked by (and must never destroy) this audit trail.
    """

    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_organization_id_created_at", "organization_id", "created_at"),
        Index("ix_audit_logs_actor_user_id", "actor_user_id"),
    )

    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL")
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    action: Mapped[str] = mapped_column(String(100))  # e.g. "domain.created"
    target_type: Mapped[str | None] = mapped_column(String(50))
    target_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    # Safe, redacted context only. Never passwords, tokens or credentials.
    details: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
