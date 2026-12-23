"""SMTP TLS reports (TLS-RPT, RFC 8460) behind parsedmarc, plus our data rules.

parsedmarc validates the JSON (required fields, policy types, counts, IP addresses, a
size cap); this converts its output and applies the same domain, date and size rules
DMARC reports get (validator.py), so a report is stored whole or not at all.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import parsedmarc

from app.parser.adapter import ParseErrorCode, ReportParseError
from app.parser.validator import (
    CLOCK_SKEW,
    EARLIEST_REPORT,
    MAX_DOMAIN,
    MAX_PERIOD,
    domain_covers,
)

MAX_TEXT = 255
MAX_CONTACT = 512
MAX_POLICIES = 1_000
MAX_SESSIONS = 2**53  # JSON numbers above this are not exact anyway


@dataclass(frozen=True)
class NormalizedTlsReport:
    external_report_id: str
    reporter_org: str
    contact_info: str | None
    date_begin: datetime
    date_end: datetime
    successful_sessions: int
    failed_sessions: int
    policies: list[dict[str, Any]]  # parsedmarc's policy dicts, as stored


def _fail(message: str) -> ReportParseError:
    return ReportParseError(ParseErrorCode.VALIDATION_FAILED, message)


def _datetime(value: str) -> datetime:
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        raise _fail(f"invalid date-time {value[:40]!r}") from None
    return moment.astimezone(UTC) if moment.tzinfo else moment.replace(tzinfo=UTC)


def parse_tls_report(
    document: bytes, *, registered_domain: str, now: datetime | None = None
) -> NormalizedTlsReport:
    """Parse and validate ONE TLS-RPT JSON document. Raises ReportParseError."""
    try:
        parsed: Any = parsedmarc.parse_smtp_tls_report_json(document)
    except parsedmarc.InvalidSMTPTLSReport as exc:
        raise ReportParseError(ParseErrorCode.INVALID_REPORT, str(exc)) from exc

    policies: list[dict[str, Any]] = parsed["policies"]
    if not policies:
        raise _fail("report has no policies")
    if len(policies) > MAX_POLICIES:
        raise _fail(f"more than {MAX_POLICIES} policies")
    for policy in policies:
        domain = policy["policy_domain"].strip().lower().rstrip(".")
        if not domain_covers(registered_domain, domain):
            raise ReportParseError(
                ParseErrorCode.DOMAIN_MISMATCH,
                f"report is for {domain}, endpoint belongs to {registered_domain}",
            )
        if len(domain) > MAX_DOMAIN:
            raise _fail("policy domain too long")

    report_id, reporter = parsed["report_id"].strip(), parsed["organization_name"].strip()
    if not report_id or len(report_id) > MAX_TEXT:
        raise _fail("report-id missing or too long")
    if not reporter or len(reporter) > MAX_TEXT:
        raise _fail("organization-name missing or too long")

    begin, end = _datetime(parsed["begin_date"]), _datetime(parsed["end_date"])
    now = now or datetime.now(UTC)
    if end < begin:
        raise _fail("date range ends before it begins")
    if begin < EARLIEST_REPORT:
        raise _fail("date range begins before 2010")
    if end > now + CLOCK_SKEW:
        raise _fail("date range ends in the future")
    if end - begin > MAX_PERIOD:
        raise _fail("date range longer than 31 days")

    successful = sum(p["successful_session_count"] for p in policies)
    failed = sum(p["failed_session_count"] for p in policies)
    if successful > MAX_SESSIONS or failed > MAX_SESSIONS:
        raise _fail("session count out of range")

    contact = parsed["contact_info"]
    contact = ", ".join(contact) if isinstance(contact, list) else contact
    return NormalizedTlsReport(
        external_report_id=report_id,
        reporter_org=reporter,
        contact_info=contact.strip()[:MAX_CONTACT] or None,  # informational only
        date_begin=begin,
        date_end=end,
        successful_sessions=successful,
        failed_sessions=failed,
        policies=policies,
    )
