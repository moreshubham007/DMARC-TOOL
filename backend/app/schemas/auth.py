from pydantic import BaseModel, Field

from app.database.models.enums import MemberRole, OrganizationStatus


class Message(BaseModel):
    detail: str


class RegisterRequest(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=256)
    full_name: str | None = Field(default=None, max_length=200)
    turnstile_token: str = Field(default="", max_length=2048)


class SignUpCheck(BaseModel):
    turnstile_site_key: str | None  # None: the form has no check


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
    time_zone: str | None  # None: the device's


class UpdateMeRequest(BaseModel):
    # Only its form is checked: the browser knows the zones, and works out the times.
    time_zone: str | None = Field(
        max_length=64, pattern=r"^[A-Za-z0-9_+-]+(/[A-Za-z0-9_+-]+){0,2}$"
    )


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
