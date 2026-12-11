import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.database.models.enums import MemberRole, OrganizationStatus


class SwitchOrganizationRequest(BaseModel):
    slug: str = Field(min_length=1, max_length=63)


class UpdateOrganizationRequest(BaseModel):
    name: str = Field(min_length=2, max_length=200)


class CurrentOrganization(BaseModel):
    slug: str
    name: str
    status: OrganizationStatus
    role: MemberRole


class MemberOut(BaseModel):
    id: uuid.UUID  # membership id, used for role changes / removal
    email: str
    full_name: str | None
    role: MemberRole
    joined_at: datetime
    is_you: bool


class InviteRequest(BaseModel):
    email: str = Field(max_length=320)
    role: MemberRole


class InvitationOut(BaseModel):
    id: uuid.UUID
    email: str
    role: MemberRole
    invited_at: datetime
    expires_at: datetime


class ChangeRoleRequest(BaseModel):
    role: MemberRole


class InvitationAccepted(BaseModel):
    organization: CurrentOrganization


class TransferOwnershipRequest(BaseModel):
    member_id: uuid.UUID


class AuditLogEntryOut(BaseModel):
    id: uuid.UUID
    action: str
    actor_email: str | None  # null for system actions
    target_type: str | None
    target_id: uuid.UUID | None
    details: dict[str, Any] | None
    created_at: datetime
