"""Support chat API schemas."""

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.database.models.enums import SupportAuthor, SupportKind, SupportStatus, SupportTopic


class SupportMessageOut(BaseModel):
    author: SupportAuthor
    body: str
    created_at: datetime


class SupportTicketOut(BaseModel):
    id: uuid.UUID
    reference: str  # REQ-1042 or CASE-1043
    kind: SupportKind
    topic: SupportTopic
    status: SupportStatus
    created_at: datetime
    updated_at: datetime
    reply_due_at: datetime | None  # set while waiting on support
    overdue: bool


class SupportTicketDetailOut(SupportTicketOut):
    messages: list[SupportMessageOut]


class PlatformSupportTicketOut(SupportTicketOut):
    requester_email: str
    organization_name: str | None


class PlatformSupportTicketDetailOut(PlatformSupportTicketOut):
    messages: list[SupportMessageOut]


class NewTicketRequest(BaseModel):
    topic: SupportTopic
    message: str = Field(min_length=1, max_length=5000)


class NewMessageRequest(BaseModel):
    message: str = Field(min_length=1, max_length=5000)
