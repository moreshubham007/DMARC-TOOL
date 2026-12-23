import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.database.models.enums import DmarcPolicy, DnsCheckStatus, DnsCheckType, DomainStatus
from app.services.dns.instructions import Publisher


class AddDomainRequest(BaseModel):
    domain: str = Field(min_length=1, max_length=300)


class DomainOut(BaseModel):
    id: uuid.UUID
    domain_name: str
    status: DomainStatus
    dmarc_policy: DmarcPolicy | None  # last observed published policy
    subdomain_policy: DmarcPolicy | None
    pct: int | None
    dns_checked_at: datetime | None
    created_at: datetime


class FindingOut(BaseModel):
    level: Literal["error", "warning"]
    message: str


class DnsCheckOut(BaseModel):
    check_type: DnsCheckType
    queried_name: str
    status: DnsCheckStatus
    value: str | None
    detail: str | None
    findings: list[FindingOut]  # SPF and DKIM only
    checked_at: datetime


class EmailHealthOut(BaseModel):
    """The latest SPF check and the DKIM keys checked with it. spf is null before the
    first check; dkim is empty until reports show a selector signing for the domain."""

    spf: DnsCheckOut | None
    dkim: list[DnsCheckOut]


class DnsRecordInstruction(BaseModel):
    record_type: str
    name: str
    value: str | None  # null: no safe suggestion, read `note`
    publisher: Publisher  # who must publish it: customer or platform
    note: str


class ReportingSetupOut(BaseModel):
    domain_name: str
    reporting_address: str
    dmarc_status: DnsCheckStatus | None
    authorization_status: DnsCheckStatus | None
    dmarc_record: DnsRecordInstruction
    authorization_record: DnsRecordInstruction
    tls_rpt_record: DnsRecordInstruction  # optional: asks senders for SMTP TLS reports
    dns_record_detected: bool  # our address is in the published rua=
    verified: bool  # DNS fully configured
    reports_received: bool  # at least one report email accepted
    last_checked_at: datetime | None


class DomainCreatedOut(BaseModel):
    domain: DomainOut
    setup: ReportingSetupOut


class SenderStatOut(BaseModel):
    name: str  # sender name, or the IP when it has none
    messages: int
    passed: int


class PolicyGuideOut(BaseModel):
    """Where the domain is on the way to p=reject and whether it can take the next step."""

    step: Literal["setup", "monitor", "quarantine", "reject", "protected"]
    policy: DmarcPolicy | None
    subdomain_policy: DmarcPolicy | None
    pct: int | None
    policy_since: datetime | None
    window_days: int
    min_days: int
    pass_target: float
    days_with_data: int
    messages: int
    own_messages: int  # from senders with any DMARC-passing mail
    own_passed: int
    other_failing: int  # failing mail from senders that never pass
    to_fix: list[SenderStatOut]
    ready: bool
    next_step: str | None
    next_record: str | None  # only when ready
    message: str
