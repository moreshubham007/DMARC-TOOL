"""Platform admin API schemas (app/api/v1/platform.py). Cross-tenant: unlike every
other response in this app, organization_id and user_id appear directly here."""

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.database.models.enums import MemberRole, OrganizationStatus


class PlatformOrganizationOut(BaseModel):
    id: uuid.UUID
    slug: str
    name: str
    status: OrganizationStatus
    created_at: datetime
    member_count: int
    domain_count: int
    owner_email: str | None


class PlatformOrgMemberOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str | None
    role: MemberRole


class PlatformOrganizationDetailOut(BaseModel):
    id: uuid.UUID
    slug: str
    name: str
    status: OrganizationStatus
    created_at: datetime
    domain_count: int
    members: list[PlatformOrgMemberOut]
    domain_names: list[str]


class CreateOrganizationForUserRequest(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    owner_email: str = Field(max_length=320)


class AddMemberRequest(BaseModel):
    email: str = Field(max_length=320)
    role: MemberRole


class CreateUserRequest(BaseModel):
    email: str = Field(max_length=320)
    full_name: str | None = Field(default=None, max_length=200)


class PlatformUserOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str | None
    is_active: bool
    is_platform_admin: bool
    email_verified: bool
    created_at: datetime
    organization_count: int


class PlatformUserOrgOut(BaseModel):
    slug: str
    name: str
    role: MemberRole


class PlatformUserDetailOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str | None
    is_active: bool
    is_platform_admin: bool
    email_verified: bool
    created_at: datetime
    organizations: list[PlatformUserOrgOut]


class ReportingAddressOut(BaseModel):
    current: str  # what every setup page tells customers to publish
    previous: list[str]  # still accepted, newest first


class SetReportingAddressRequest(BaseModel):
    address: str = Field(max_length=320)
