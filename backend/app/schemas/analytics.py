"""Analytics API responses (plan §9 "Reports and analytics").

All counts are MESSAGE counts (sum of <count>), never record-row counts.
"""

import uuid
from datetime import date, datetime
from typing import Generic, TypeVar

from pydantic import BaseModel

from app.database.models.enums import (
    AlignmentMode,
    AttachmentStatus,
    AuthMethod,
    AuthResultValue,
    Disposition,
    DmarcPolicy,
    DomainStatus,
    IngestionStatus,
    JobStatus,
    PolicyEvalResult,
    SpfScope,
)

T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int
    page_size: int


class Period(BaseModel):
    start: date  # inclusive, UTC day
    end: date  # inclusive, UTC day


class MessageSummary(BaseModel):
    messages: int
    dmarc_pass: int  # aligned DKIM OR aligned SPF passed; counted once per message
    dmarc_fail: int
    dmarc_pass_rate: float | None  # 0..1, null when there are no messages
    dkim_aligned_pass: int  # reporter's policy_evaluated dkim = pass
    spf_aligned_pass: int  # reporter's policy_evaluated spf = pass
    both_aligned_pass: int
    dkim_raw_pass: int  # at least one raw DKIM pass in auth_results (aligned or not)
    spf_raw_pass: int
    disposition_none: int
    disposition_quarantine: int
    disposition_reject: int


class DomainReportingStatus(BaseModel):
    id: uuid.UUID
    domain_name: str
    status: DomainStatus  # DNS configuration state
    dmarc_policy: DmarcPolicy | None
    dns_checked_at: datetime | None
    reports_received: bool  # any report ever stored (independent of DNS state)
    last_report_at: datetime | None
    messages: int  # in the selected period
    dmarc_pass: int


class ReportListItem(BaseModel):
    id: uuid.UUID
    domain_id: uuid.UUID
    domain_name: str
    reporter_org: str
    external_report_id: str
    date_begin: datetime
    date_end: datetime
    policy_p: DmarcPolicy
    records: int
    messages: int
    dmarc_pass: int
    dmarc_fail: int


class SenderOut(BaseModel):
    """Who sends from an IP, from forward-confirmed reverse DNS. All null until looked up
    (usually within minutes) or when the IP has no trustworthy hostname."""

    name: str | None  # "Twilio SendGrid", or the hostname's base domain
    category: str | None  # "Marketing", "Email Provider", "ISP", ...
    hostname: str | None


class SourceSummary(BaseModel):
    source_ip: str
    sender: SenderOut
    messages: int
    dmarc_pass: int
    dmarc_fail: int
    dmarc_pass_rate: float | None
    dkim_aligned_pass: int
    spf_aligned_pass: int
    reports: int
    first_seen: datetime
    last_seen: datetime


class Overview(BaseModel):
    period: Period
    domain_id: uuid.UUID | None
    summary: MessageSummary
    reports: int
    domains: list[DomainReportingStatus]
    recent_reports: list[ReportListItem]
    top_sources: list[SourceSummary]


class TrendPoint(BaseModel):
    date: date  # first UTC day of the bucket
    messages: int
    dmarc_pass: int
    dmarc_fail: int
    dkim_aligned_pass: int
    spf_aligned_pass: int


class Trends(BaseModel):
    period: Period
    interval: str  # "day" | "week"
    points: list[TrendPoint]


class AuthResultOut(BaseModel):
    method: AuthMethod
    domain: str
    result: AuthResultValue
    selector: str | None
    scope: SpfScope | None
    human_result: str | None
    aligned: bool | None


class OverrideReason(BaseModel):
    type: str
    comment: str


class RecordOut(BaseModel):
    id: uuid.UUID
    source_ip: str
    message_count: int
    header_from: str
    envelope_from: str | None
    envelope_to: str | None
    disposition: Disposition
    eval_dkim: PolicyEvalResult | None  # reporter-evaluated (aligned)
    eval_spf: PolicyEvalResult | None
    dmarc_pass: bool
    override_reasons: list[OverrideReason]
    auth_results: list[AuthResultOut]


class PolicyPublished(BaseModel):
    domain: str
    p: DmarcPolicy
    sp: DmarcPolicy | None
    pct: int | None
    adkim: AlignmentMode | None
    aspf: AlignmentMode | None
    fo: str | None


class ReportDetail(BaseModel):
    id: uuid.UUID
    domain_id: uuid.UUID
    domain_name: str
    reporter_org: str
    reporter_email: str | None
    external_report_id: str
    date_begin: datetime
    date_end: datetime
    received_at: datetime
    policy: PolicyPublished
    summary: MessageSummary
    records: Page[RecordOut]


class SourceRecordOut(RecordOut):
    report_id: uuid.UUID
    reporter_org: str
    domain_name: str
    date_begin: datetime
    date_end: datetime


class Breakdown(BaseModel):
    key: str
    messages: int
    dmarc_pass: int
    dmarc_fail: int


class SourceDetail(BaseModel):
    source_ip: str
    sender: SenderOut
    period: Period
    summary: MessageSummary
    header_from: list[Breakdown]
    reporters: list[Breakdown]
    records: Page[SourceRecordOut]


class IngestionAttachmentOut(BaseModel):
    filename: str | None
    size_bytes: int
    detected_type: str | None
    status: AttachmentStatus
    rejection_reason: str | None
    job_status: JobStatus | None
    job_error_code: str | None
    reports: int  # new reports stored from this file (duplicates are not counted)


class IngestionLogOut(BaseModel):
    id: uuid.UUID
    received_at: datetime  # when we received it
    message_date: datetime | None  # Date: header (set by the sender)
    sender: str | None
    domain_name: str | None
    status: IngestionStatus
    error_code: str | None
    attachments: list[IngestionAttachmentOut]


# --------------------------------------------------------------------------- TLS reports
# Counts are SMTP sessions (connection attempts), as the sender reported them.


class TlsFailure(BaseModel):
    result_type: str  # RFC 8460 section 4.3, e.g. certificate-expired, starttls-not-supported
    receiving_mx_hostname: str | None
    sessions: int


class TlsSummary(BaseModel):
    period: Period
    reports: int
    successful_sessions: int
    failed_sessions: int
    failures: list[TlsFailure]  # largest first, at most 20 rows


class TlsReportListItem(BaseModel):
    id: uuid.UUID
    domain_id: uuid.UUID
    domain_name: str
    reporter_org: str
    external_report_id: str
    date_begin: datetime
    date_end: datetime
    policy_types: list[str]  # sts, tlsa, no-policy-found
    successful_sessions: int
    failed_sessions: int
