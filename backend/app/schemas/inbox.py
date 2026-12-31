import uuid
from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, Field, SecretStr, model_validator

from app.database.models.enums import (
    AiLabel,
    AiStatus,
    InboxAccountStatus,
    InboxFolderRole,
    InboxProvider,
    MemberRole,
    ScheduledStatus,
)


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
    # Copy only mail that arrived from then on; empty: the whole history window.
    sync_from: AwareDatetime | None = None


class ReconnectMailboxRequest(MailServerIn):
    pass


class UpdateMailboxRequest(BaseModel):
    display_name: str | None = Field(default=None, max_length=200)
    paused: bool | None = None


class SignInRequest(BaseModel):
    account_id: uuid.UUID | None = None  # reconnect this mailbox; empty to connect a new one
    sync_from: AwareDatetime | None = None  # a new mailbox's start, as in ConnectMailboxRequest


class SignInOut(BaseModel):
    url: str  # the provider's sign-in page


class SignInClientOut(BaseModel):
    """Our OAuth client, for a customer's admin to allow it. None: no such sign-in here."""

    client_id: str | None  # what a Google Workspace admin trusts
    admin_consent_url: str | None  # Microsoft: where a Microsoft 365 admin approves us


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
    sync_from: datetime | None  # mail from before this isn't copied
    created_at: datetime
    connected_by: str | None
    has_access: bool  # may read its mail
    can_manage: bool  # may change, reconnect or remove it


class AccessMemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    full_name: str | None
    role: MemberRole
    has_access: bool


class UpdateAccessRequest(BaseModel):
    user_ids: list[uuid.UUID] = Field(max_length=1000)  # everyone who may read the mailbox


class FolderOut(BaseModel):
    id: uuid.UUID
    account_id: uuid.UUID
    name: str  # for display, with "/" between levels
    role: InboxFolderRole
    unread: int
    total: int


class AddressOut(BaseModel):
    name: str | None
    address: str | None


class AttachmentOut(BaseModel):
    part: str  # the IMAP part number, used to download it
    filename: str | None
    content_type: str
    size: int | None
    content_id: str | None = None  # set for images shown inside the HTML


class MessageSummaryOut(BaseModel):
    id: uuid.UUID
    account_id: uuid.UUID
    mailbox: str  # the mailbox's name, or its address
    folder_id: uuid.UUID
    from_name: str | None
    from_address: str | None
    subject: str | None
    snippet: str
    received_at: datetime
    seen: bool
    flagged: bool
    answered: bool
    forwarded: bool
    has_attachments: bool
    ai_label: AiLabel | None
    size: int
    to_preview: list[AddressOut]  # the first To addresses: Sent and Drafts list these
    to_count: int
    # Listed as conversations: its messages in the mailbox and their senders, first to last.
    thread_count: int = 1
    participants: list[AddressOut] = []


class MessagePage(BaseModel):
    items: list[MessageSummaryOut]
    total: int
    next_cursor: str | None  # pass back as `cursor` for the next items; None at the end


class SyncOut(BaseModel):
    queued: int  # mailboxes whose sync started (one already running is left to finish)


class RecipientsOut(BaseModel):
    to: list[AddressOut]
    cc: list[AddressOut]


class MessageOut(MessageSummaryOut):
    folder: str
    to: list[AddressOut]
    cc: list[AddressOut]
    reply_to: list[AddressOut]
    sent_at: datetime | None
    body_text: str | None
    body_html: str | None  # sanitized when the message was copied
    attachments: list[AttachmentOut]
    reply_recipients: RecipientsOut  # who Reply and Reply all would send to
    reply_all_recipients: RecipientsOut
    ai_status: AiStatus | None
    ai_summary: str | None  # model output: plain text, possibly inaccurate


class UpdateMessageRequest(BaseModel):
    seen: bool | None = None
    flagged: bool | None = None


# What a mail action does, as Outlook would: delete moves to Trash; archive to Archive (or
# Gmail's All Mail); junk to Junk; not_junk back to the Inbox; move to `folder_id`.
MailAction = Literal[
    "read",
    "unread",
    "flag",
    "unflag",
    "delete",
    "delete_forever",
    "archive",
    "junk",
    "not_junk",
    "move",
]


class MessageActionRequest(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    action: MailAction
    folder_id: uuid.UUID | None = None  # where "move" puts them: a folder of their mailbox
    whole_threads: bool = False  # and the rest of each one's conversation in its folder


class ActionOut(BaseModel):
    changed: int  # those already where the action puts them are left as they are


MAX_RECIPIENTS = 50  # To, Cc and Bcc together, per message
SIGNATURE_LIMIT = 20 * 1024


class AddressIn(BaseModel):
    name: str | None = Field(default=None, max_length=300)
    address: str = Field(max_length=320)


# new mail, a reply (or reply all) to `message_id`, or a forward of it
SendMode = Literal["new", "reply", "forward"]


class SendRequest(BaseModel):
    """Mail written in the inbox. New mail names the mailbox it goes from; a reply or a
    forward names its message, and goes from that message's mailbox."""

    mode: SendMode
    account_id: uuid.UUID | None = None
    message_id: uuid.UUID | None = None
    to: list[AddressIn] = Field(default_factory=list, max_length=MAX_RECIPIENTS)
    cc: list[AddressIn] = Field(default_factory=list, max_length=MAX_RECIPIENTS)
    bcc: list[AddressIn] = Field(default_factory=list, max_length=MAX_RECIPIENTS)
    subject: str = Field(default="", max_length=998)
    html: str = Field(default="", max_length=256 * 1024)  # as much as is kept of received mail
    # A forward: the original's attachments that go with it, by part number.
    forward_parts: list[Annotated[str, Field(max_length=50, pattern=r"^\d+(\.\d+)*$")]] = Field(
        default_factory=list, max_length=100
    )

    @model_validator(mode="after")
    def _names_where_it_comes_from(self) -> Self:
        new = self.mode == "new"
        if new != (self.account_id is not None) or new == (self.message_id is not None):
            raise ValueError("New mail names its mailbox; a reply or a forward, its message.")
        return self


class SendOut(BaseModel):
    refused: list[str]  # recipients the mail server refused; everyone else got it


class ScheduledOut(BaseModel):
    """Mail the member wrote to go out later, or that couldn't."""

    id: uuid.UUID
    mailbox: str
    recipients: list[str]
    subject: str
    body_text: str
    attachments: int
    send_at: datetime
    status: ScheduledStatus  # "sending" from the moment it is due
    error: str | None


class RescheduleRequest(BaseModel):
    send_at: AwareDatetime | None  # None: now


class SignatureOut(BaseModel):
    account_id: uuid.UUID
    html: str  # sanitized; empty for none


class SignatureRequest(BaseModel):
    html: str = Field(max_length=SIGNATURE_LIMIT)
