import uuid
from datetime import datetime

from pydantic import BaseModel, Field, SecretStr

from app.database.models.enums import InboxAccountStatus, InboxProvider


class MailServerIn(BaseModel):
    imap_host: str = Field(min_length=1, max_length=253)
    imap_port: int = 993
    smtp_host: str | None = Field(default=None, max_length=253)  # empty: no replies
    smtp_port: int = 465
    username: str | None = Field(default=None, max_length=320)  # default: the address
    password: SecretStr = Field(min_length=1, max_length=1000)


class ConnectMailboxRequest(MailServerIn):
    email_address: str = Field(min_length=3, max_length=320)
    display_name: str | None = Field(default=None, max_length=200)


class ReconnectMailboxRequest(MailServerIn):
    pass


class UpdateMailboxRequest(BaseModel):
    display_name: str | None = Field(default=None, max_length=200)
    paused: bool | None = None


class MailboxOut(BaseModel):
    id: uuid.UUID
    provider: InboxProvider
    email_address: str
    display_name: str | None
    imap_host: str
    imap_port: int
    smtp_host: str | None
    smtp_port: int | None
    username: str
    status: InboxAccountStatus
    last_error: str | None
    last_synced_at: datetime | None
    created_at: datetime
    connected_by: str | None
    has_access: bool  # may read its mail
    can_manage: bool  # may change, reconnect or remove it
