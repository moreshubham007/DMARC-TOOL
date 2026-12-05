"""Updates API schemas ("announcements" in the code): what a user sees and acknowledges,
and what the platform admin posts and tracks."""

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.database.models.enums import AnnouncementKind


class AnnouncementOut(BaseModel):
    """An update as one user sees it."""

    id: uuid.UUID
    title: str
    body: str
    kind: AnnouncementKind
    created_at: datetime
    acknowledged_at: datetime | None


class PlatformAnnouncementOut(BaseModel):
    id: uuid.UUID
    title: str
    body: str
    kind: AnnouncementKind
    created_at: datetime
    acknowledged_count: int
    audience_count: int  # active, verified users who had an account when it was posted


class CreateAnnouncementRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=5000)
    kind: AnnouncementKind = AnnouncementKind.INFO


class UpdateAnnouncementRequest(BaseModel):
    """Every field optional; an omitted one is unchanged."""

    title: str | None = Field(default=None, min_length=1, max_length=200)
    body: str | None = Field(default=None, min_length=1, max_length=5000)
    kind: AnnouncementKind | None = None


class AudienceMemberOut(BaseModel):
    email: str
    full_name: str | None
    acknowledged_at: datetime | None  # None: not acknowledged yet
