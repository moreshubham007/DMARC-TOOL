"""All ORM models. Importing this package registers every table on Base.metadata."""

from app.database.models.ai import AiExplanation, AiSettings, AiUsage, PlatformAiSettings
from app.database.models.announcement import Announcement, AnnouncementAcknowledgement
from app.database.models.audit import AuditLog
from app.database.models.auth import OrganizationInvitation, UserSession, UserToken
from app.database.models.base import Base
from app.database.models.billing import Discount, Payment, Plan, Subscription
from app.database.models.domain import DnsCheck, Domain, ReportingAddress, ReportingEndpoint
from app.database.models.inbox import (
    InboxAccount,
    InboxAccountAccess,
    InboxFolder,
    InboxMessage,
    InboxScheduledMail,
    InboxSignature,
    PlatformOAuthClient,
)
from app.database.models.ingestion import (
    Attachment,
    EmailIngestion,
    MailboxAccount,
    ProcessingJob,
)
from app.database.models.report import AuthResult, DmarcRecord, DmarcReport, TlsReport
from app.database.models.sender import SenderName
from app.database.models.support import SupportMessage, SupportTicket
from app.database.models.tenancy import Organization, OrganizationMember, User

__all__ = [
    "AiExplanation",
    "AiSettings",
    "AiUsage",
    "Announcement",
    "AnnouncementAcknowledgement",
    "Attachment",
    "AuditLog",
    "AuthResult",
    "Base",
    "Discount",
    "DmarcRecord",
    "DmarcReport",
    "DnsCheck",
    "Domain",
    "EmailIngestion",
    "InboxAccount",
    "InboxAccountAccess",
    "InboxFolder",
    "InboxMessage",
    "InboxScheduledMail",
    "InboxSignature",
    "MailboxAccount",
    "Organization",
    "OrganizationInvitation",
    "OrganizationMember",
    "Payment",
    "Plan",
    "PlatformAiSettings",
    "PlatformOAuthClient",
    "ProcessingJob",
    "ReportingAddress",
    "ReportingEndpoint",
    "SenderName",
    "Subscription",
    "SupportMessage",
    "SupportTicket",
    "TlsReport",
    "User",
    "UserSession",
    "UserToken",
]
