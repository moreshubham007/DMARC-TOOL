import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.database.models import AuditLog


def record_audit(
    db: Session,
    *,
    action: str,
    organization_id: uuid.UUID | None,
    actor_user_id: uuid.UUID | None,
    target_type: str | None = None,
    target_id: uuid.UUID | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Append an audit entry. `details` must never contain secrets, tokens or passwords."""
    db.add(
        AuditLog(
            action=action,
            organization_id=organization_id,
            actor_user_id=actor_user_id,
            target_type=target_type,
            target_id=target_id,
            details=details,
        )
    )
    db.flush()  # sessions use autoflush=False; never leave audit entries pending
