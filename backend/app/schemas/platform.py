"""Platform admin API schemas (app/api/v1/platform.py). Cross-tenant: unlike every
other response in this app, organization_id and user_id appear directly here."""

import uuid
from datetime import datetime

from pydantic import BaseModel, Field, SecretStr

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


class PlatformSignInOut(BaseModel):
    """Google or Microsoft sign-in for mailboxes, for platform admins. The secret is never
    returned."""

    saved: bool  # set in the admin panel: it replaces *_OAUTH_* from the environment
    environment_client: bool  # the environment has a client, used while none is saved
    client_id: str | None  # in use; None while this sign-in is off
    redirect_uri: str  # to add to the OAuth client (Google) or app registration (Microsoft)
    scope: str  # what mailboxes sign in with: Google's Data access page lists it
    app_url: str  # the home page and privacy policy the provider asks for
    mailboxes: int  # connected with this provider: a new client ID signs them all out
    updated_at: datetime | None  # when it was saved


class SetSignInClientRequest(BaseModel):
    """Without client_secret, the saved one is kept (same client ID only)."""

    client_id: str = Field(max_length=255)
    client_secret: SecretStr | None = Field(default=None, min_length=1, max_length=255)
