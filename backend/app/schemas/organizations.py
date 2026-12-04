import uuid
from datetime import datetime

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


class ChangeRoleRequest(BaseModel):
    role: MemberRole


class InvitationAccepted(BaseModel):
    organization: CurrentOrganization
