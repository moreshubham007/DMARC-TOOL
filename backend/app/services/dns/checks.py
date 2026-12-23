"""DMARC and external-reporting-authorization checks (pure: resolver in, outcome out)."""

from dataclasses import dataclass
from typing import Literal

from app.database.models.enums import DnsCheckStatus, DnsCheckType
from app.services.dns.dmarc_record import (
    DmarcRecord,
    DmarcSyntaxError,
    is_dmarc_record,
    parse_dmarc_record,
)
from app.services.dns.resolver import LookupStatus, TxtLookup, TxtResolver

TRANSIENT_STATUSES = frozenset({DnsCheckStatus.TIMEOUT, DnsCheckStatus.ERROR})


@dataclass(frozen=True)
class Finding:
    """A problem worth telling the customer about. error: mail fails or is at risk now."""

    level: Literal["error", "warning"]
    message: str


@dataclass(frozen=True)
class DnsCheckOutcome:
    check_type: DnsCheckType
    queried_name: str
    status: DnsCheckStatus
    value: str | None = None
    detail: str | None = None
    record: DmarcRecord | None = None
    findings: tuple[Finding, ...] = ()

    @property
    def is_transient(self) -> bool:
        return self.status in TRANSIENT_STATUSES


def dmarc_query_name(domain: str) -> str:
    return f"_dmarc.{domain}"


def authorization_query_name(domain: str, reporting_domain: str) -> str:
    """RFC 7489 §7.1: <customer-domain>._report._dmarc.<destination-domain>."""
    return f"{domain}._report._dmarc.{reporting_domain}"


def _lookup_failure(
    check_type: DnsCheckType, name: str, lookup: TxtLookup
) -> DnsCheckOutcome | None:
    if lookup.status == LookupStatus.TIMEOUT:
        return DnsCheckOutcome(check_type, name, DnsCheckStatus.TIMEOUT, detail=lookup.detail)
    if lookup.status == LookupStatus.ERROR:
        return DnsCheckOutcome(check_type, name, DnsCheckStatus.ERROR, detail=lookup.detail)
    if lookup.status == LookupStatus.NOT_FOUND:
        return DnsCheckOutcome(check_type, name, DnsCheckStatus.MISSING, detail="No TXT record.")
    return None


def check_dmarc(resolver: TxtResolver, domain: str) -> DnsCheckOutcome:
    name = dmarc_query_name(domain)
    lookup = resolver.lookup_txt(name)
    if failure := _lookup_failure(DnsCheckType.DMARC, name, lookup):
        return failure

    candidates = [r for r in lookup.records if is_dmarc_record(r)]
    if not candidates:
        return DnsCheckOutcome(
            DnsCheckType.DMARC,
            name,
            DnsCheckStatus.MISSING,
            value="\n".join(lookup.records),
            detail="TXT records exist, but none start with v=DMARC1.",
        )
    if len(candidates) > 1:
        # RFC 7489 §6.6.3: more than one DMARC record means no policy applies.
        return DnsCheckOutcome(
            DnsCheckType.DMARC,
            name,
            DnsCheckStatus.MULTIPLE,
            value="\n".join(candidates),
            detail="More than one DMARC record is published; receivers ignore all of them.",
        )
    try:
        record = parse_dmarc_record(candidates[0])
    except DmarcSyntaxError as exc:
        return DnsCheckOutcome(
            DnsCheckType.DMARC, name, DnsCheckStatus.MALFORMED, value=candidates[0], detail=str(exc)
        )
    return DnsCheckOutcome(
        DnsCheckType.DMARC,
        name,
        DnsCheckStatus.VALID,
        value=candidates[0],
        detail="; ".join(record.warnings) or None,
        record=record,
    )


def check_report_authorization(
    resolver: TxtResolver, domain: str, reporting_domain: str
) -> DnsCheckOutcome:
    """Verify the reporting domain authorizes receiving reports for `domain`.

    The record lives in the *reporting* domain's zone (operated by the platform),
    either per customer domain or as a wildcard *._report._dmarc.<reporting domain>.
    """
    name = authorization_query_name(domain, reporting_domain)
    lookup = resolver.lookup_txt(name)
    if failure := _lookup_failure(DnsCheckType.REPORT_AUTHORIZATION, name, lookup):
        return failure
    if any(is_dmarc_record(r) for r in lookup.records):
        return DnsCheckOutcome(
            DnsCheckType.REPORT_AUTHORIZATION, name, DnsCheckStatus.VALID, value="v=DMARC1"
        )
    return DnsCheckOutcome(
        DnsCheckType.REPORT_AUTHORIZATION,
        name,
        DnsCheckStatus.MALFORMED,
        value="\n".join(lookup.records),
        detail="TXT record exists but does not start with v=DMARC1.",
    )
