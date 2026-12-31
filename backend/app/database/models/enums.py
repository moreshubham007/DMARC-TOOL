"""Enumerations stored as VARCHAR + CHECK constraint (not native PostgreSQL ENUM types).

VARCHAR + CHECK keeps Alembic migrations simple when values are added later.
The stored value is always the enum *value* (lowercase string).
"""

from enum import StrEnum


class OrganizationStatus(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"


class MemberRole(StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    ANALYST = "analyst"
    VIEWER = "viewer"


class DomainStatus(StrEnum):
    PENDING = "pending"  # added, reporting not yet verified
    ACTIVE = "active"  # reporting configuration verified
    DISABLED = "disabled"


class DmarcPolicy(StrEnum):
    NONE = "none"
    QUARANTINE = "quarantine"
    REJECT = "reject"


class AlignmentMode(StrEnum):
    RELAXED = "r"
    STRICT = "s"


class EndpointStatus(StrEnum):
    ACTIVE = "active"
    REVOKED = "revoked"


class DnsCheckType(StrEnum):
    DMARC = "dmarc"  # _dmarc.<domain> TXT
    REPORT_AUTHORIZATION = "report_authorization"  # <domain>._report._dmarc.<reporting domain>
    SPF = "spf"  # <domain> TXT v=spf1, with its include: chain
    DKIM = "dkim"  # <selector>._domainkey.<domain>, for selectors seen in reports


class DnsCheckStatus(StrEnum):
    VALID = "valid"
    MISSING = "missing"
    MALFORMED = "malformed"
    MULTIPLE = "multiple"
    TIMEOUT = "timeout"
    ERROR = "error"


class MailboxProvider(StrEnum):
    IMAP = "imap"


class MailboxStatus(StrEnum):
    ACTIVE = "active"
    DISABLED = "disabled"
    ERROR = "error"


class IngestionStatus(StrEnum):
    RECEIVED = "received"
    UNMATCHED = "unmatched"
    QUARANTINED = "quarantined"
    EXTRACTED = "extracted"
    DUPLICATE = "duplicate"  # same Message-ID already ingested for this endpoint
    REJECTED = "rejected"
    FAILED = "failed"  # gave up after max attempts


class AttachmentStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    QUARANTINED = "quarantined"
    PARSED = "parsed"
    FAILED = "failed"


class JobTaskType(StrEnum):
    EXTRACT_ATTACHMENTS = "extract_attachments"
    PARSE_ATTACHMENT = "parse_attachment"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class Disposition(StrEnum):
    NONE = "none"
    QUARANTINE = "quarantine"
    REJECT = "reject"


class PolicyEvalResult(StrEnum):
    """Reporter-evaluated (aligned) result from <policy_evaluated>."""

    PASS = "pass"  # noqa: S105  # DMARC result value, not a password
    FAIL = "fail"


class AuthMethod(StrEnum):
    SPF = "spf"
    DKIM = "dkim"


class AuthResultValue(StrEnum):
    """Raw SPF/DKIM result from <auth_results> (union of RFC 7489 Appendix C values)."""

    NONE = "none"
    PASS = "pass"  # noqa: S105  # DMARC result value, not a password
    FAIL = "fail"
    SOFTFAIL = "softfail"
    NEUTRAL = "neutral"
    POLICY = "policy"
    TEMPERROR = "temperror"
    PERMERROR = "permerror"


class SpfScope(StrEnum):
    MFROM = "mfrom"
    HELO = "helo"


class UserTokenPurpose(StrEnum):
    EMAIL_VERIFICATION = "email_verification"
    PASSWORD_RESET = "password_reset"  # noqa: S105  # token purpose, not a password


class BillingInterval(StrEnum):
    MONTHLY = "monthly"
    YEARLY = "yearly"


class PlanStatus(StrEnum):
    DRAFT = "draft"  # not offered yet; assignable by an operator
    ACTIVE = "active"  # offered to customers
    ARCHIVED = "archived"  # no new subscriptions; existing ones keep working


class DiscountType(StrEnum):
    PERCENTAGE = "percentage"
    FIXED = "fixed"


class SubscriptionStatus(StrEnum):
    ACTIVE = "active"
    PAST_DUE = "past_due"  # payment failed; access continues during the grace period
    CANCELED = "canceled"


class PaymentStatus(StrEnum):
    CREATED = "created"  # Razorpay order exists; the customer has not paid yet
    PAID = "paid"
    FAILED = "failed"


class AnnouncementKind(StrEnum):
    INFO = "info"
    FEATURE = "feature"
    MAINTENANCE = "maintenance"
    INCIDENT = "incident"


class SupportKind(StrEnum):
    REQUEST = "request"  # REQ-n: a question or something the customer wants
    CASE = "case"  # CASE-n: something is wrong


class SupportTopic(StrEnum):
    QUESTION = "question"
    FEATURE_REQUEST = "feature_request"
    ACCOUNT_CHANGE = "account_change"
    SOMETHING_BROKEN = "something_broken"
    BILLING_PROBLEM = "billing_problem"
    REPORTS_MISSING = "reports_missing"


class SupportStatus(StrEnum):
    WAITING = "waiting"  # on the support team; the reply clock is running
    ANSWERED = "answered"  # support replied last
    CLOSED = "closed"


class SupportAuthor(StrEnum):
    CUSTOMER = "customer"
    SUPPORT = "support"


class InboxProvider(StrEnum):
    IMAP = "imap"  # any provider, logged in with a (app) password
    GOOGLE = "google"  # OAuth; IMAP with XOAUTH2, replies through the Gmail API
    MICROSOFT = "microsoft"  # OAuth; IMAP with XOAUTH2, replies through Microsoft Graph


class InboxAccountStatus(StrEnum):
    SYNCING = "syncing"  # first copy of the last INBOX_HISTORY_DAYS still running
    ACTIVE = "active"
    AUTH_FAILED = "auth_failed"  # login refused; waits for the user to reconnect
    ERROR = "error"  # anything else; retried with back-off
    PAUSED = "paused"  # turned off by the user


class InboxFolderRole(StrEnum):
    """From the folder's SPECIAL-USE flag (RFC 6154), or its name when the server has none."""

    INBOX = "inbox"
    SENT = "sent"
    DRAFTS = "drafts"
    TRASH = "trash"
    JUNK = "junk"
    ARCHIVE = "archive"
    OTHER = "other"


class AiMode(StrEnum):
    PLATFORM = "platform"  # Inbox Fairy's key, counted against the plan's monthly limit
    OWN = "own"  # the organization's own provider key; their provider bills them


class AiProvider(StrEnum):
    """Providers whose API terms say they don't train on API data (checked 2026-12)."""

    ANTHROPIC = "anthropic"
    OPENAI = "openai"
    XAI = "xai"
    GROQ = "groq"


class AiLabel(StrEnum):
    INTERESTED = "interested"
    NOT_INTERESTED = "not_interested"
    MEETING_REQUEST = "meeting_request"
    QUESTION = "question"
    OUT_OF_OFFICE = "out_of_office"
    UNSUBSCRIBE = "unsubscribe"
    AUTO_REPLY = "auto_reply"  # automatic replies and bounces
    OTHER = "other"


class AiStatus(StrEnum):
    """A reply's summary. NULL on messages that never qualified (not a new Inbox reply)."""

    PENDING = "pending"
    DONE = "done"
    SKIPPED = "skipped"  # AI was turned off, or nothing to summarize, by the time it ran
    OVER_QUOTA = "over_quota"  # the month's platform summaries were used up
    FAILED = "failed"


class ScheduledStatus(StrEnum):
    """Mail to send later. Once it has gone out to everyone, its row is deleted."""

    WAITING = "waiting"
    SENDING = "sending"
    FAILED = "failed"  # it did not go out
    UNSURE = "unsure"  # it may have gone out: never sent again unless its writer asks
    PARTLY = "partly"  # it went out, but the mail server refused some recipients
