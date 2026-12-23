"""A guided path to p=reject, from the domain's own report data.

Steps: none -> quarantine -> reject (each at 100%), then sp=reject for subdomains. The next
step is suggested once the domain has MIN_DAYS days of reports in the last WINDOW_DAYS and
its own senders pass DMARC at least PASS_TARGET of the time. A sender (named from reverse
DNS, else its IP) counts as the domain's own when any of its mail passed: its failures are
usually a misconfiguration a stricter policy would wrongly block. Senders that never pass
are usually spoofing or forwarding, which is what the stricter policy is meant to stop.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from sqlalchemy import Date, cast, distinct, func, select
from sqlalchemy.orm import Session

from app.database.models import DmarcRecord, DmarcReport, DnsCheck, SenderName
from app.database.models.enums import DmarcPolicy, DnsCheckStatus, DnsCheckType
from app.services import analytics_service, domain_service
from app.services.dns.checks import TRANSIENT_STATUSES
from app.services.dns.dmarc_record import DmarcRecord as PublishedRecord
from app.services.dns.dmarc_record import DmarcSyntaxError, parse_dmarc_record, render_tags

WINDOW_DAYS = 30
MIN_DAYS = 14
PASS_TARGET = 0.98
MAX_TO_FIX = 5

Step = Literal["setup", "monitor", "quarantine", "reject", "protected"]


@dataclass(frozen=True)
class SenderStat:
    name: str  # sender name, or the IP when it has none
    messages: int
    passed: int


@dataclass(frozen=True)
class PolicyGuide:
    step: Step
    policy: DmarcPolicy | None
    subdomain_policy: DmarcPolicy | None
    pct: int | None
    policy_since: datetime | None  # first DNS check that saw the current p=
    days_with_data: int
    messages: int
    own_messages: int  # from senders with any passing mail
    own_passed: int
    other_failing: int  # failing mail from senders that never pass
    to_fix: list[SenderStat]  # own senders with failing mail, worst first
    ready: bool
    next_step: str | None  # "p=quarantine", "p=reject", "pct=100", "sp=reject"
    next_record: str | None  # the full record to publish, only when ready
    message: str


def _published(db: Session, organization_id: uuid.UUID, domain_id: uuid.UUID) -> list[DnsCheck]:
    """DMARC checks with a definite answer, newest first. A timeout says nothing about
    the record, so it neither hides it nor ends the current policy's run."""
    return list(
        db.scalars(
            select(DnsCheck)
            .where(
                DnsCheck.organization_id == organization_id,
                DnsCheck.domain_id == domain_id,
                DnsCheck.check_type == DnsCheckType.DMARC,
                DnsCheck.status.not_in(TRANSIENT_STATUSES),
            )
            .order_by(DnsCheck.checked_at.desc())
            .limit(500)  # shortcut: ~4 months of 6-hourly checks; enough to date a change
        )
    )


def _parse(check: DnsCheck) -> PublishedRecord | None:
    if check.status != DnsCheckStatus.VALID:
        return None
    try:
        return parse_dmarc_record(check.value or "")
    except DmarcSyntaxError:
        return None


def _since(checks: list[DnsCheck], policy: DmarcPolicy) -> datetime | None:
    since = None
    for check in checks:
        record = _parse(check)
        if record is None or record.policy != policy:
            break
        since = check.checked_at
    return since


def _with(record: PublishedRecord, name: str, value: str) -> str:
    """The record with one tag set and pct= dropped (100%, the default)."""
    tags = [(k, v) for k, v in record.tags if k != "pct"]
    names = [k for k, _ in tags]
    if name in names:
        tags[names.index(name)] = (name, value)
    else:
        tags.insert(names.index("p") + 1 if "p" in names else len(tags), (name, value))
    return render_tags(tags)


def _next(record: PublishedRecord) -> tuple[Step, str | None, str | None]:
    """(current step, next step label, next record) for a published record."""
    full = record.pct is None or record.pct == 100
    if record.policy == DmarcPolicy.NONE:
        return "monitor", "p=quarantine", _with(record, "p", "quarantine")
    if record.policy == DmarcPolicy.QUARANTINE:
        if not full:
            return "quarantine", "pct=100", _with(record, "p", "quarantine")
        return "quarantine", "p=reject", _with(record, "p", "reject")
    if not full:
        return "reject", "pct=100", _with(record, "p", "reject")
    if record.subdomain_policy in (DmarcPolicy.NONE, DmarcPolicy.QUARANTINE):
        return "reject", "sp=reject", _with(record, "sp", "reject")
    return "protected", None, None


def build(
    db: Session, organization_id: uuid.UUID, domain_id: uuid.UUID, *, today: date | None = None
) -> PolicyGuide:
    today = today or datetime.now(UTC).date()
    domain_service.get_domain(db, organization_id, domain_id)  # 404 for other tenants
    checks = _published(db, organization_id, domain_id)
    record = _parse(checks[0]) if checks else None

    scope = analytics_service.make_scope(
        db,
        organization_id,
        start=today - timedelta(days=WINDOW_DAYS - 1),
        end=today,
        domain_id=domain_id,
        today=today,
    )
    sender = func.coalesce(SenderName.name, func.host(DmarcRecord.source_ip))
    rows = db.execute(
        analytics_service._records(
            scope,
            sender.label("sender"),
            func.sum(DmarcRecord.message_count).label("messages"),
            analytics_service._PASS.label("passed"),
        )
        .outerjoin(SenderName, SenderName.ip == DmarcRecord.source_ip)
        .group_by(sender)
    ).all()
    stats = [SenderStat(r.sender, int(r.messages), int(r.passed)) for r in rows]
    own = [s for s in stats if s.passed > 0]
    to_fix = sorted((s for s in own if s.messages > s.passed), key=lambda s: s.passed - s.messages)
    days = db.scalar(
        select(func.count(distinct(cast(DmarcReport.date_begin, Date)))).where(
            *analytics_service._report_filters(scope)
        )
    )
    days_with_data = int(days or 0)
    own_messages = sum(s.messages for s in own)
    own_passed = sum(s.passed for s in own)
    other_failing = sum(s.messages for s in stats if s.passed == 0)
    rate = own_passed / own_messages if own_messages else None
    since = _since(checks, record.policy) if record else None

    ready, next_record = False, None
    if record is None:
        step: Step = "setup"
        next_step = None
        message = "Publish a DMARC record first: the setup instructions show the record to add."
    else:
        step, next_step, candidate = _next(record)
        settled = record.policy == DmarcPolicy.NONE or (
            since is not None and today - since.date() >= timedelta(days=MIN_DAYS)
        )
        if next_step is None:
            message = (
                "Your domain is fully protected: receivers reject mail that fails DMARC, for "
                "subdomains too. Keep an eye on new senders so your own mail keeps passing."
            )
        elif days_with_data < MIN_DAYS:
            message = (
                f"Keep collecting reports before moving to {next_step}: {days_with_data} of "
                f"{MIN_DAYS} days so far. Receivers send reports about once a day."
            )
        elif rate is None or rate < PASS_TARGET:
            shown = "none" if rate is None else f"{rate:.1%}"
            message = (
                f"Only {shown} of mail from your own senders passes DMARC; aim for "
                f"{PASS_TARGET:.0%} before moving to {next_step}. Fix the senders below "
                "first: each needs SPF or DKIM set up for your domain."
            )
        elif not settled and since is not None:
            message = (
                f"You moved to p={record.policy.value} on {since:%d %b %Y}. Wait until "
                f"{since + timedelta(days=MIN_DAYS):%d %b %Y} to be sure none of your own "
                f"mail is affected before moving to {next_step}."
            )
        else:
            ready, next_record = True, candidate
            message = (
                f"Ready: {rate:.1%} of mail from your own senders passed DMARC over the last "
                f"{days_with_data} days. Publish this record to move to {next_step}."
            )
            if other_failing:
                message += (
                    f" {other_failing:,} failing messages came from senders that never pass, "
                    "usually spoofing or forwarding; this is the mail it stops."
                )

    return PolicyGuide(
        step=step,
        policy=record.policy if record else None,
        subdomain_policy=record.subdomain_policy if record else None,
        pct=record.pct if record else None,
        policy_since=since,
        days_with_data=days_with_data,
        messages=sum(s.messages for s in stats),
        own_messages=own_messages,
        own_passed=own_passed,
        other_failing=other_failing,
        to_fix=to_fix[:MAX_TO_FIX],
        ready=ready,
        next_step=next_step,
        next_record=next_record,
        message=message,
    )
