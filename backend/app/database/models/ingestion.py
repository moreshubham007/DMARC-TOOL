import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database.models.base import (
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    str_enum,
)
from app.database.models.enums import (
    AttachmentStatus,
    IngestionStatus,
    JobStatus,
    JobTaskType,
    MailboxProvider,
    MailboxStatus,
)

_SHA256_HEX = "^[0-9a-f]{64}$"


class MailboxAccount(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Central (platform-owned) reporting mailbox. Not tenant-owned."""

    __tablename__ = "mailbox_accounts"
    __table_args__ = (CheckConstraint("port BETWEEN 1 AND 65535", name="port_range"),)

    name: Mapped[str] = mapped_column(String(100), unique=True)
    provider: Mapped[MailboxProvider] = mapped_column(
        str_enum(MailboxProvider, "provider"),
        default=MailboxProvider.IMAP,
        server_default=MailboxProvider.IMAP.value,
    )
    host: Mapped[str] = mapped_column(String(253))
    port: Mapped[int] = mapped_column(default=993, server_default=text("993"))
    username: Mapped[str] = mapped_column(String(320))
    # Reference to a secret in the secret store / deployment secrets.
    # The credential itself is never stored in this table.
    credential_ref: Mapped[str] = mapped_column(String(255))
    status: Mapped[MailboxStatus] = mapped_column(
        str_enum(MailboxStatus, "status"),
        default=MailboxStatus.ACTIVE,
        server_default=MailboxStatus.ACTIVE.value,
    )
    last_polled_at: Mapped[datetime | None]
    last_successful_poll_at: Mapped[datetime | None]


class EmailIngestion(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One received email. Tenant is unknown until the report's domain is resolved to
    its verified owner, so organization_id / reporting_endpoint_id are NULL for
    unmatched mail."""

    __tablename__ = "email_ingestion"
    __table_args__ = (
        # Idempotency: an IMAP message is identified by mailbox, folder, UIDVALIDITY and UID.
        UniqueConstraint("mailbox_account_id", "imap_folder", "imap_uidvalidity", "imap_uid"),
        UniqueConstraint("organization_id", "id"),
        ForeignKeyConstraint(
            ["organization_id", "reporting_endpoint_id"],
            ["reporting_endpoints.organization_id", "reporting_endpoints.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "(organization_id IS NULL) = (reporting_endpoint_id IS NULL)",
            name="tenant_matches_endpoint",
        ),
        Index("ix_email_ingestion_status_created_at", "status", "created_at"),
        Index("ix_email_ingestion_message_id", "message_id"),
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
    )

    mailbox_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("mailbox_accounts.id", ondelete="RESTRICT")
    )
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT")
    )
    reporting_endpoint_id: Mapped[uuid.UUID | None]
    imap_folder: Mapped[str] = mapped_column(String(255))
    imap_uidvalidity: Mapped[int] = mapped_column(BigInteger)
    imap_uid: Mapped[int] = mapped_column(BigInteger)
    message_id: Mapped[str | None] = mapped_column(String(998))
    sender: Mapped[str | None] = mapped_column(String(320))
    received_at: Mapped[datetime | None]
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[IngestionStatus] = mapped_column(
        str_enum(IngestionStatus, "status"),
        default=IngestionStatus.RECEIVED,
        server_default=IngestionStatus.RECEIVED.value,
    )
    error_code: Mapped[str | None] = mapped_column(String(64))
    attempts: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    # The raw recipient address is deliberately not stored: older ones carry a token.


class Attachment(UUIDPrimaryKeyMixin, TimestampMixin, TenantMixin, Base):
    """Attachment extracted from a matched ingestion. Unmatched mail is quarantined
    at the ingestion level, so every attachment row belongs to a tenant."""

    __tablename__ = "attachments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "ingestion_id"],
            ["email_ingestion.organization_id", "email_ingestion.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("organization_id", "id"),
        # Same file in the same email is processed once.
        UniqueConstraint("ingestion_id", "sha256"),
        Index("ix_attachments_sha256", "sha256"),
        CheckConstraint(f"sha256 ~ '{_SHA256_HEX}'", name="sha256_format"),
        CheckConstraint("size_bytes >= 0", name="size_non_negative"),
    )

    ingestion_id: Mapped[uuid.UUID]
    filename: Mapped[str | None] = mapped_column(String(255))  # sanitized, display only
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    declared_content_type: Mapped[str | None] = mapped_column(String(127))
    detected_type: Mapped[str | None] = mapped_column(String(32))  # from file signature
    storage_key: Mapped[str | None] = mapped_column(String(512))
    status: Mapped[AttachmentStatus] = mapped_column(
        str_enum(AttachmentStatus, "status"),
        default=AttachmentStatus.PENDING,
        server_default=AttachmentStatus.PENDING.value,
    )
    rejection_reason: Mapped[str | None] = mapped_column(String(255))


class ProcessingJob(UUIDPrimaryKeyMixin, TimestampMixin, TenantMixin, Base):
    __tablename__ = "processing_jobs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "ingestion_id"],
            ["email_ingestion.organization_id", "email_ingestion.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "attachment_id"],
            ["attachments.organization_id", "attachments.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("ingestion_id IS NOT NULL OR attachment_id IS NOT NULL", name="has_target"),
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
        # Monitoring: queue depth and oldest queued job.
        Index("ix_processing_jobs_status_created_at", "status", "created_at"),
        Index("ix_processing_jobs_organization_id_ingestion_id", "organization_id", "ingestion_id"),
        Index(
            "ix_processing_jobs_organization_id_attachment_id", "organization_id", "attachment_id"
        ),
    )

    ingestion_id: Mapped[uuid.UUID | None]
    attachment_id: Mapped[uuid.UUID | None]
    task_type: Mapped[JobTaskType] = mapped_column(str_enum(JobTaskType, "task_type"))
    status: Mapped[JobStatus] = mapped_column(
        str_enum(JobStatus, "status"),
        default=JobStatus.QUEUED,
        server_default=JobStatus.QUEUED.value,
    )
    attempts: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    # Machine-readable failure class (see app/parser/adapter.py ParseErrorCode).
    error_code: Mapped[str | None] = mapped_column(String(64))
    last_error: Mapped[str | None] = mapped_column(Text)  # sanitized; no tokens or credentials
    celery_task_id: Mapped[str | None] = mapped_column(String(155))
    # Set after the job was handed to the queue. NULL + old created_at = dispatch failed.
    dispatched_at: Mapped[datetime | None]
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
