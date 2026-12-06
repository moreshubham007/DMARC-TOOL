"""Data rules applied to every normalized report before it is stored (plan §8.4)."""

from datetime import UTC, datetime, timedelta

from app.parser.adapter import ParseErrorCode, ReportParseError
from app.parser.schemas import NormalizedReport

EARLIEST_REPORT = datetime(2010, 1, 1, tzinfo=UTC)  # DMARC predates nothing earlier
MAX_PERIOD = timedelta(days=31)
CLOCK_SKEW = timedelta(days=2)
MAX_MESSAGE_COUNT = 2**31 - 1
MAX_RECORDS = 200_000
MAX_DOMAIN = 253


def _fail(message: str) -> ReportParseError:
    return ReportParseError(ParseErrorCode.VALIDATION_FAILED, message)


def domain_covers(registered: str, policy_domain: str) -> bool:
    """A report belongs to a registered domain if it is for that domain or a subdomain."""
    return policy_domain == registered or policy_domain.endswith("." + registered)


def validate_report(
    report: NormalizedReport, *, registered_domain: str, now: datetime | None = None
) -> None:
    now = now or datetime.now(UTC)

    if not domain_covers(registered_domain, report.policy_domain):
        raise ReportParseError(
            ParseErrorCode.DOMAIN_MISMATCH,
            f"report is for {report.policy_domain}, endpoint belongs to {registered_domain}",
        )
    if len(report.policy_domain) > MAX_DOMAIN:
        raise _fail("policy domain too long")

    if report.date_end < report.date_begin:
        raise _fail("date range ends before it begins")
    if report.date_begin < EARLIEST_REPORT:
        raise _fail("date range begins before 2010")
    if report.date_end > now + CLOCK_SKEW:
        raise _fail("date range ends in the future")
    if report.date_end - report.date_begin > MAX_PERIOD:
        raise _fail("date range longer than 31 days")

    if report.policy_pct is not None and not 0 <= report.policy_pct <= 100:
        raise _fail("pct outside 0-100")

    if len(report.records) > MAX_RECORDS:
        raise _fail(f"more than {MAX_RECORDS} records")
    for index, record in enumerate(report.records):
        if not 0 <= record.message_count <= MAX_MESSAGE_COUNT:
            raise _fail(f"record {index}: message count out of range")
        for name in (record.header_from, record.envelope_from, record.envelope_to):
            if name is not None and len(name) > MAX_DOMAIN:
                raise _fail(f"record {index}: domain too long")
        for result in record.auth_results:
            if len(result.domain) > MAX_DOMAIN:
                raise _fail(f"record {index}: auth result domain too long")
