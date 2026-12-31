"""Master inbox: an organization's own mailboxes and a copy of their recent mail.

The copy is a cache of the customer's mailbox, not a record we must keep: removing a
mailbox (or the organization) deletes its folders and messages with it (ON DELETE CASCADE).
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Computed,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    false,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.database.models.base import (
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    str_enum,
)
from app.database.models.enums import (
    AiLabel,
    AiStatus,
    InboxAccountStatus,
    InboxFolderRole,
    InboxProvider,
    ScheduledStatus,
)


def _tenant_account_fk() -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ["organization_id", "account_id"],
        ["inbox_accounts.organization_id", "inbox_accounts.id"],
        ondelete="CASCADE",
    )


class InboxAccount(UUIDPrimaryKeyMixin, TimestampMixin, TenantMixin, Base):
    """A connected mailbox. Credentials are encrypted (app/core/crypto.py), never returned."""

    __tablename__ = "inbox_accounts"
    __table_args__ = (
        UniqueConstraint("organization_id", "email_address"),
        UniqueConstraint("organization_id", "id"),  # target for tenant-safe composite FKs
        CheckConstraint("email_address = lower(email_address)", name="email_lowercase"),
        CheckConstraint("imap_port BETWEEN 1 AND 65535", name="imap_port_range"),
        CheckConstraint("smtp_port IS NULL OR smtp_port BETWEEN 1 AND 65535", name="smtp_port"),
        Index("ix_inbox_accounts_status_sync_lease_until", "status", "sync_lease_until"),
    )

    provider: Mapped[InboxProvider] = mapped_column(str_enum(InboxProvider, "provider"))
    email_address: Mapped[str] = mapped_column(String(320))
    display_name: Mapped[str | None] = mapped_column(String(200))
    imap_host: Mapped[str] = mapped_column(String(253))
    imap_port: Mapped[int] = mapped_column(default=993, server_default=text("993"))
    # None for Google and Microsoft: their replies go through an HTTPS API.
    smtp_host: Mapped[str | None] = mapped_column(String(253))
    smtp_port: Mapped[int | None]
    username: Mapped[str] = mapped_column(String(320))
    credentials_encrypted: Mapped[bytes] = mapped_column(LargeBinary)
    status: Mapped[InboxAccountStatus] = mapped_column(
        str_enum(InboxAccountStatus, "status"),
        default=InboxAccountStatus.SYNCING,
        server_default=InboxAccountStatus.SYNCING.value,
    )
    last_error: Mapped[str | None] = mapped_column(String(500))  # safe to show the user
    last_synced_at: Mapped[datetime | None]
    # A worker holds the mailbox until then; only one sync runs per mailbox at a time.
    sync_lease_until: Mapped[datetime | None]
    # Mail that arrived earlier is not copied. None: the whole history window.
    sync_from: Mapped[datetime | None]
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class InboxAccountAccess(UUIDPrimaryKeyMixin, TimestampMixin, TenantMixin, Base):
    """Who may read a mailbox. Tied to the membership, so it goes when the member does."""

    __tablename__ = "inbox_account_access"
    __table_args__ = (
        _tenant_account_fk(),
        ForeignKeyConstraint(
            ["organization_id", "user_id"],
            ["organization_members.organization_id", "organization_members.user_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("account_id", "user_id"),
        Index("ix_inbox_account_access_organization_id_user_id", "organization_id", "user_id"),
    )

    account_id: Mapped[uuid.UUID]
    user_id: Mapped[uuid.UUID]
    granted_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class InboxFolder(UUIDPrimaryKeyMixin, TimestampMixin, TenantMixin, Base):
    __tablename__ = "inbox_folders"
    __table_args__ = (
        _tenant_account_fk(),
        UniqueConstraint("account_id", "name"),
        UniqueConstraint("organization_id", "id"),
    )

    account_id: Mapped[uuid.UUID]
    name: Mapped[str] = mapped_column(String(1000))  # as the server names it (modified UTF-7)
    display_name: Mapped[str] = mapped_column(String(1000))
    role: Mapped[InboxFolderRole] = mapped_column(str_enum(InboxFolderRole, "role"))
    uidvalidity: Mapped[int | None] = mapped_column(BigInteger)
    uidnext: Mapped[int | None] = mapped_column(BigInteger)  # first UID not yet seen
    highestmodseq: Mapped[int | None] = mapped_column(BigInteger)  # CONDSTORE servers only
    # Backfill walks down from the newest mail; None once it reached the history limit.
    backfill_below_uid: Mapped[int | None] = mapped_column(BigInteger)
    last_synced_at: Mapped[datetime | None]
    # Last full comparison with the server (deletions, and flags without CONDSTORE).
    reconciled_at: Mapped[datetime | None]


_FILENAMES = "jsonb_path_query_array(attachments, '$[*].filename ? (@ != null)')"


class InboxMessage(UUIDPrimaryKeyMixin, TimestampMixin, TenantMixin, Base):
    __tablename__ = "inbox_messages"
    __table_args__ = (
        _tenant_account_fk(),
        ForeignKeyConstraint(
            ["organization_id", "folder_id"],
            ["inbox_folders.organization_id", "inbox_folders.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("folder_id", "uid"),
        UniqueConstraint("organization_id", "id"),
        Index("ix_inbox_messages_account_id_received_at", "account_id", "received_at"),
        Index("ix_inbox_messages_folder_id_received_at", "folder_id", "received_at"),
        Index("ix_inbox_messages_account_id_thread_key", "account_id", "thread_key"),
        Index("ix_inbox_messages_search", "search", postgresql_using="gin"),
        Index(
            "ix_inbox_messages_search_fuzzy",
            "search_fuzzy",
            postgresql_using="gin",
            postgresql_ops={"search_fuzzy": "gin_trgm_ops"},
        ),
    )

    account_id: Mapped[uuid.UUID]
    folder_id: Mapped[uuid.UUID]
    uid: Mapped[int] = mapped_column(BigInteger)
    message_id: Mapped[str | None] = mapped_column(String(998))
    in_reply_to: Mapped[str | None] = mapped_column(String(998))
    references_header: Mapped[str | None] = mapped_column(Text)
    thread_key: Mapped[str | None] = mapped_column(String(998))  # ParsedMessage.thread_key
    from_name: Mapped[str | None] = mapped_column(String(300))
    from_address: Mapped[str | None] = mapped_column(String(320))
    # [{"name": ..., "address": ...}]
    to_addresses: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    cc_addresses: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    reply_to_addresses: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    subject: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime | None]  # the Date header, as the sender claims it
    received_at: Mapped[datetime]  # IMAP INTERNALDATE: when the server got it
    seen: Mapped[bool] = mapped_column(default=False, server_default=false())
    flagged: Mapped[bool] = mapped_column(default=False, server_default=false())
    answered: Mapped[bool] = mapped_column(default=False, server_default=false())
    forwarded: Mapped[bool] = mapped_column(default=False, server_default=false())  # $Forwarded
    size: Mapped[int]
    snippet: Mapped[str] = mapped_column(String(300), default="", server_default="")
    body_text: Mapped[str | None] = mapped_column(Text)
    body_html: Mapped[str | None] = mapped_column(Text)  # sanitized before it is stored
    # [{"part": "2", "filename": ..., "content_type": ..., "size": ...}]
    attachments: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # AI reply summary (app/inbox/ai.py): only new replies in an Inbox, when AI is on.
    # Model output, so it is shown as plain text and marked as possibly inaccurate.
    ai_status: Mapped[AiStatus | None] = mapped_column(str_enum(AiStatus, "ai_status"))
    ai_summary: Mapped[str | None] = mapped_column(String(300))
    ai_label: Mapped[AiLabel | None] = mapped_column(str_enum(AiLabel, "ai_label"))
    ai_summarized_at: Mapped[datetime | None]
    # Weighted for ts_rank: subject, then sender, then To, Cc and file names, then the text.
    search: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed(
            "setweight(to_tsvector('simple'::regconfig, coalesce(subject, '')), 'A') || "
            "setweight(to_tsvector('simple'::regconfig, "
            "coalesce(from_name, '') || ' ' || coalesce(from_address, '')), 'B') || "
            "setweight(jsonb_to_tsvector("
            "'simple'::regconfig, to_addresses, '[\"string\"]'), 'C') || "
            "setweight(jsonb_to_tsvector("
            "'simple'::regconfig, cc_addresses, '[\"string\"]'), 'C') || "
            "setweight(jsonb_to_tsvector("
            f"'simple'::regconfig, {_FILENAMES}, '[\"string\"]'), 'C') || "
            # Again in words: PostgreSQL reads "q3-report_final.pdf" as one.
            "setweight(to_tsvector('simple'::regconfig, "
            f"translate({_FILENAMES}::text, '._-', '   ')), 'C') || "
            "to_tsvector('simple'::regconfig, coalesce(body_text, ''))",
            persisted=True,
        ),
    )
    # The subject and sender, for searches with typos (pg_trgm)
    search_fuzzy: Mapped[str] = mapped_column(
        Text,
        Computed(
            "coalesce(subject, '') || ' ' || coalesce(from_name, '') || ' ' || "
            "coalesce(from_address, '')",
            persisted=True,
        ),
    )


class InboxSignature(UUIDPrimaryKeyMixin, TimestampMixin, TenantMixin, Base):
    """A member's signature for mail they write from a mailbox, as in Outlook: one per
    mailbox. Sanitized HTML. Goes with the member's access, the mailbox or the member."""

    __tablename__ = "inbox_signatures"
    __table_args__ = (
        _tenant_account_fk(),
        ForeignKeyConstraint(
            ["organization_id", "user_id"],
            ["organization_members.organization_id", "organization_members.user_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("account_id", "user_id"),
    )

    account_id: Mapped[uuid.UUID]
    user_id: Mapped[uuid.UUID]
    html: Mapped[str] = mapped_column(Text)


class InboxScheduledMail(UUIDPrimaryKeyMixin, TimestampMixin, TenantMixin, Base):
    """Mail a member wrote to go out later, as the finished message, attachments included.
    Goes with the mailbox or the member, so neither's mail is sent once they are gone."""

    __tablename__ = "inbox_scheduled_mail"
    __table_args__ = (
        _tenant_account_fk(),
        ForeignKeyConstraint(
            ["organization_id", "user_id"],
            ["organization_members.organization_id", "organization_members.user_id"],
            ondelete="CASCADE",
        ),
    )

    account_id: Mapped[uuid.UUID]
    user_id: Mapped[uuid.UUID]
    send_at: Mapped[datetime]
    status: Mapped[ScheduledStatus] = mapped_column(
        str_enum(ScheduledStatus, "status"),
        default=ScheduledStatus.WAITING,
        server_default=ScheduledStatus.WAITING.value,
    )
    claimed_at: Mapped[datetime | None]  # when a worker began to send it
    error: Mapped[str | None] = mapped_column(Text)  # to show its writer
    subject: Mapped[str] = mapped_column(Text)
    body_text: Mapped[str] = mapped_column(Text)  # what the member wrote, without the quote
    details: Mapped[dict[str, Any]] = mapped_column(JSONB)  # for the audit log once it is sent
    message_id: Mapped[str] = mapped_column(Text)
    # The message it answers or forwards. No foreign key: our copy may be deleted meanwhile.
    original_id: Mapped[uuid.UUID | None]
    raw: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)


class PlatformOAuthClient(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """The OAuth client a provider's mailboxes sign in with, saved by a platform admin
    (Platform → Settings → Google APIs or Microsoft Entra): it replaces GOOGLE_OAUTH_* or
    MICROSOFT_OAUTH_* from the environment. Platform-wide, one row per provider at most;
    the secret is encrypted and never returned."""

    __tablename__ = "platform_oauth_clients"

    provider: Mapped[InboxProvider] = mapped_column(
        str_enum(InboxProvider, "provider"), unique=True
    )
    client_id: Mapped[str] = mapped_column(String(255))
    client_secret_encrypted: Mapped[bytes] = mapped_column(LargeBinary)
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
