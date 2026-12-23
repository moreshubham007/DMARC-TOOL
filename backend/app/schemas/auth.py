from pydantic import BaseModel, Field

from app.database.models.enums import MemberRole, OrganizationStatus


class Message(BaseModel):
    detail: str


class RegisterRequest(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=256)
    full_name: str | None = Field(default=None, max_length=200)


class LoginRequest(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=256)


class TokenRequest(BaseModel):
    token: str = Field(min_length=10, max_length=200)


class EmailRequest(BaseModel):
    email: str = Field(max_length=320)


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    password: str = Field(max_length=256)


class UserOut(BaseModel):
    email: str
    full_name: str | None
    email_verified: bool
    is_platform_admin: bool


class OrganizationSummary(BaseModel):
    """Organizations are identified by slug; internal IDs are never exposed."""

    slug: str
    name: str
    role: MemberRole
    status: OrganizationStatus


class MeResponse(BaseModel):
    user: UserOut
    organizations: list[OrganizationSummary]
    current_organization: str | None  # slug
    csrf_token: str
    unacknowledged_updates: int  # posted by the platform admin; drives the nav badge
    inbox_unread: int  # unread mail in the Inboxes this member may read; the nav badge
