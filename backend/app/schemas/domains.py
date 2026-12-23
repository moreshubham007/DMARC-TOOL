import uuid
from datetime import datetime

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


class DnsCheckOut(BaseModel):
    check_type: DnsCheckType
    queried_name: str
    status: DnsCheckStatus
    value: str | None
    detail: str | None
    checked_at: datetime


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
