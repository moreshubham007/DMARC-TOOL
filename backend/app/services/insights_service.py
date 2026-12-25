"""AI for DMARC data: the facts the AI reads, explanations (asking for one, and the saved
ones), the monthly summary email, and questions (Ask AI).

The facts are numbers Inbox Fairy already worked out (app/ai/insights.py says how the model
reads them): never raw report files or email content. Each explanation covers the last
WINDOW_DAYS days and is saved, one per domain and one per sending IP, so every member sees
it without using the AI allowance again; asking again replaces it. Questions are answered
with read-only lookups in the asker's organization, and nothing of them is stored.
"""

import json
import logging
import uuid
from collections.abc import Callable
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

import pydantic
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from app.ai import insights, providers
from app.core.rate_limit import RateLimiter, get_rate_limiter
from app.database.models import (
    AiExplanation,
    AiSettings,
    DnsCheck,
    Organization,
    OrganizationMember,
    User,
)
from app.database.models.enums import (
    AiProvider,
    DnsCheckStatus,
    DnsCheckType,
    MemberRole,
    OrganizationStatus,
)
from app.database.session import one_run
from app.schemas.ai import ChatMessage, ExplanationOut
from app.schemas.analytics import DomainReportingStatus, MessageSummary, Period, SourceSummary
from app.services import (
    ai_service,
    analytics_service,
    domain_service,
    policy_guide,
    tls_report_service,
)
from app.services.analytics_service import Scope
from app.services.email import OutgoingEmail, monthly_summary_email
from app.services.errors import ServiceError, UnavailableError, ValidationError
from app.services.org_service import OrgContext

logger = logging.getLogger(__name__)

WINDOW_DAYS = policy_guide.WINDOW_DAYS  # the same 30 days the policy guide judges
TOP_SENDERS = 15


def _scopes(
    db: Session, organization_id: uuid.UUID, today: date, domain_id: uuid.UUID | None = None
) -> tuple[Scope, Scope | None]:
    """The last WINDOW_DAYS days, and the same length before them for comparison: None when
    the plan's history doesn't reach back that far."""
    start = today - timedelta(days=WINDOW_DAYS - 1)
    current = analytics_service.make_scope(
        db, organization_id, start=start, end=today, domain_id=domain_id, today=today
    )
    before_end = start - timedelta(days=1)
    before_start = before_end - timedelta(days=WINDOW_DAYS - 1)
    previous = analytics_service.make_scope(
        db, organization_id, start=before_start, end=before_end, domain_id=domain_id, today=today
    )
    return current, previous if previous.period.start == before_start else None


def _totals(summary: MessageSummary) -> dict[str, Any]:
    totals = summary.model_dump()
    if totals["dmarc_pass_rate"] is not None:
        totals["dmarc_pass_rate"] = round(totals["dmarc_pass_rate"], 3)
    return totals


def _check(check: DnsCheck | None, *, value: bool = True) -> dict[str, Any] | None:
    if check is None:
        return None
    return {
        "name": check.queried_name,
        "status": check.status,
        "value": check.value if value else None,  # a DKIM key is long and says nothing
        "detail": check.detail,
        "findings": check.findings,
    }


def _sender(source: SourceSummary, auth: list[dict[str, Any]] | None) -> dict[str, Any]:
    sender = {
        "ip": source.source_ip,
        "name": source.sender.name,
        "category": source.sender.category,
        "hostname": source.sender.hostname,
        "messages": source.messages,
        "dmarc_pass": source.dmarc_pass,
        "dkim_aligned_pass": source.dkim_aligned_pass,
        "spf_aligned_pass": source.spf_aligned_pass,
        "auth": auth,  # only for senders with failing mail: why they fail
    }
    return {k: v for k, v in sender.items() if v is not None}


def _dns(db: Session, organization_id: uuid.UUID, domain_id: uuid.UUID) -> dict[str, Any]:
    health = domain_service.get_email_health(db, organization_id, domain_id)
    dmarc = domain_service.latest_check(db, organization_id, domain_id, DnsCheckType.DMARC)
    return {
        "dmarc": _check(dmarc),
        "spf": _check(health.spf),
        "dkim": [_check(c, value=False) for c in health.dkim],
    }


def _guide(
    db: Session, organization_id: uuid.UUID, domain_id: uuid.UUID, today: date
) -> dict[str, Any]:
    guide = policy_guide.build(db, organization_id, domain_id, today=today)
    return asdict(guide) | {
        "pass_target": policy_guide.PASS_TARGET,
        "min_days": policy_guide.MIN_DAYS,
    }


def _tls(db: Session, scope: Scope) -> dict[str, Any] | None:
    tls = tls_report_service.summary(db, scope)
    if not tls.reports:
        return None
    return {
        "reports": tls.reports,
        "successful_sessions": tls.successful_sessions,
        "failed_sessions": tls.failed_sessions,
        "failures": [f.model_dump() for f in tls.failures[:10]],
    }


def _source(db: Session, scope: Scope, ip: str) -> dict[str, Any]:
    """One sending IP over the scope's period: who it is, what it sent and why it failed."""
    detail = analytics_service.get_source(db, scope, ip, page=1, page_size=1)
    auth = analytics_service.auth_breakdown(db, scope, [detail.source_ip], per_method=5)
    return {
        "ip": detail.source_ip,
        "name": detail.sender.name,
        "category": detail.sender.category,
        "hostname": detail.sender.hostname,
        "period": scope.period.model_dump(),
        "totals": _totals(detail.summary),
        "from_domains": [b.model_dump() for b in detail.header_from[:10]],
        "reporters": [b.model_dump() for b in detail.reporters[:10]],
        "auth": auth.get(detail.source_ip, []),
    }


def domain_facts(
    db: Session, organization_id: uuid.UUID, domain_id: uuid.UUID, today: date
) -> tuple[dict[str, Any], Scope]:
    domain = domain_service.get_domain(db, organization_id, domain_id)  # 404 for other tenants
    current, previous = _scopes(db, organization_id, today, domain_id)
    senders = analytics_service.list_sources(db, current, page=1, page_size=TOP_SENDERS).items
    auth = analytics_service.auth_breakdown(
        db, current, [s.source_ip for s in senders if s.dmarc_fail]
    )
    facts = {
        "domain": domain.domain_name,
        "today": today,
        "period": current.period.model_dump(),
        "totals": _totals(analytics_service.summary(db, current)),
        "previous": _totals(analytics_service.summary(db, previous)) if previous else None,
        "policy_guide": _guide(db, organization_id, domain_id, today),
        "senders": [_sender(s, auth.get(s.source_ip)) for s in senders],
        "dns": _dns(db, organization_id, domain_id),
        "tls": _tls(db, current),
    }
    return facts, current


def source_facts(
    db: Session, organization_id: uuid.UUID, ip: str, today: date
) -> tuple[dict[str, Any], Scope]:
    current, _ = _scopes(db, organization_id, today)
    source = _source(db, current, ip)
    if not source["totals"]["messages"]:
        raise ValidationError(
            f"No reports from the last {WINDOW_DAYS} days mention this IP, so there is "
            "nothing to explain."
        )
    from_domains = [b["key"] for b in source["from_domains"]]
    spf_records: dict[str, str | None] = {}
    for domain in domain_service.list_domains(db, organization_id):
        name = domain.domain_name
        if any(f == name or f.endswith("." + name) for f in from_domains):
            check = domain_service.latest_check(db, organization_id, domain.id, DnsCheckType.SPF)
            spf_records[name] = check.value if check else None
    return source | {"today": today, "spf_records": spf_records}, current


# --------------------------------------------------------------------------- explanations


def _load(db: Session, *where: Any) -> ExplanationOut | None:
    row = db.execute(
        select(AiExplanation, func.coalesce(User.full_name, User.email))
        .outerjoin(User, User.id == AiExplanation.created_by_user_id)
        .where(*where)
    ).first()
    if row is None:
        return None
    explanation, created_by = row
    content: insights.DomainExplanation | insights.SenderExplanation = (
        insights.DomainExplanation.model_validate(explanation.content)
        if explanation.domain_id
        else insights.SenderExplanation.model_validate(explanation.content)
    )
    return ExplanationOut(
        content=content,
        period=Period(start=explanation.period_start, end=explanation.period_end),
        provider=explanation.provider,
        model=explanation.model,
        created_at=explanation.created_at,
        created_by=created_by,
    )


def get_domain_explanation(
    db: Session, organization_id: uuid.UUID, domain_id: uuid.UUID
) -> ExplanationOut | None:
    domain_service.get_domain(db, organization_id, domain_id)  # 404 for other tenants
    return _load(
        db, AiExplanation.organization_id == organization_id, AiExplanation.domain_id == domain_id
    )


def get_source_explanation(
    db: Session, organization_id: uuid.UUID, ip: str
) -> ExplanationOut | None:
    address = analytics_service.parse_ip(ip)
    return _load(
        db, AiExplanation.organization_id == organization_id, AiExplanation.source_ip == address
    )


def _save(
    db: Session,
    ctx: OrgContext,
    answer: insights.DomainExplanation | insights.SenderExplanation,
    scope: Scope,
    provider: AiProvider,
    model: str,
    *,
    domain_id: uuid.UUID | None = None,
    source_ip: str | None = None,
) -> None:
    """Replace the subject's explanation, if any: one per domain, one per IP."""
    statement = insert(AiExplanation).values(
        organization_id=ctx.organization.id,
        domain_id=domain_id,
        source_ip=analytics_service.parse_ip(source_ip) if source_ip else None,
        content=answer.model_dump(mode="json"),
        period_start=scope.period.start,
        period_end=scope.period.end,
        provider=provider,
        model=model,
        created_by_user_id=ctx.user.id,
    )
    subject = "domain_id" if domain_id else "source_ip"
    db.execute(
        statement.on_conflict_do_update(
            index_elements=["organization_id", subject],
            index_where=text(f"{subject} IS NOT NULL"),
            set_={
                name: statement.excluded[name]
                for name in (
                    "content",
                    "period_start",
                    "period_end",
                    "provider",
                    "model",
                    "created_by_user_id",
                    "created_at",
                )
            },
        )
    )
    db.flush()


def explain_domain(
    db: Session,
    ctx: OrgContext,
    domain_id: uuid.UUID,
    *,
    make_client: ai_service.AiClientFactory = providers.client_for,
    limiter: RateLimiter | None = None,
    today: date | None = None,
) -> ExplanationOut:
    org_id = ctx.organization.id
    facts, scope = domain_facts(db, org_id, domain_id, today or datetime.now(UTC).date())
    answer, provider, model = ai_service.run_for_member(
        db,
        ctx,
        lambda client: insights.explain(
            client, insights.DOMAIN_PROMPT, facts, insights.DomainExplanation
        ),
        make_client=make_client,
        limiter=limiter,
    )
    _save(db, ctx, answer, scope, provider, model, domain_id=domain_id)
    saved = get_domain_explanation(db, org_id, domain_id)
    assert saved is not None  # noqa: S101  # just saved
    return saved


def explain_source(
    db: Session,
    ctx: OrgContext,
    ip: str,
    *,
    make_client: ai_service.AiClientFactory = providers.client_for,
    limiter: RateLimiter | None = None,
    today: date | None = None,
) -> ExplanationOut:
    org_id = ctx.organization.id
    facts, scope = source_facts(db, org_id, ip, today or datetime.now(UTC).date())
    answer, provider, model = ai_service.run_for_member(
        db,
        ctx,
        lambda client: insights.explain(
            client, insights.SENDER_PROMPT, facts, insights.SenderExplanation
        ),
        make_client=make_client,
        limiter=limiter,
    )
    _save(db, ctx, answer, scope, provider, model, source_ip=facts["ip"])
    saved = get_source_explanation(db, org_id, facts["ip"])
    assert saved is not None  # noqa: S101  # just saved
    return saved


# --------------------------------------------------------------------------- monthly summary

SUMMARY_DAYS = 3  # a month's summary goes out in the first days of the next one
SUMMARIES_PER_RUN = 20
SUMMARY_DOMAINS = 25  # the busiest; the email says how many more had reports
SUMMARY_RUN = uuid.UUID("0b6a3c52-4f1e-4d8a-9c27-5e0f6d1b8a43")  # names its one_run lock
AI_WROTE = "Written by AI, so it may be inaccurate. The numbers come straight from the reports."


def _months(
    db: Session, organization_id: uuid.UUID, first: date, today: date
) -> tuple[Scope, Scope | None]:
    """The month that starts on `first`, as far as the plan's history reaches, and the month
    before it: None when the history doesn't reach all of it."""
    current = analytics_service.make_scope(
        db, organization_id, start=first, end=today.replace(day=1) - timedelta(days=1), today=today
    )
    before = (first - timedelta(days=1)).replace(day=1)
    previous = analytics_service.make_scope(
        db, organization_id, start=before, end=first - timedelta(days=1), today=today
    )
    return current, previous if previous.period.start == before else None


def _month_facts(
    db: Session,
    organization_id: uuid.UUID,
    domain: DomainReportingStatus,
    current: Scope,
    previous: Scope | None,
    today: date,
) -> tuple[dict[str, Any], MessageSummary | None]:
    """One domain's month: slimmer than an explanation's facts, as many domains share one
    prompt. No hostnames: their owners write them, and mail apps make links of them."""
    current = replace(current, domain_id=domain.id)
    before = (
        analytics_service.summary(db, replace(previous, domain_id=domain.id)) if previous else None
    )
    guide = policy_guide.build(db, organization_id, domain.id, today=today)
    failing = analytics_service.list_sources(db, current, page=1, page_size=5, only_failing=True)
    health = domain_service.get_email_health(db, organization_id, domain.id)
    dmarc = domain_service.latest_check(db, organization_id, domain.id, DnsCheckType.DMARC)
    tls = tls_report_service.summary(db, current)
    facts = {
        "domain": domain.domain_name,
        "totals": _totals(analytics_service.summary(db, current)),
        "previous": _totals(before) if before else None,
        "policy": {
            "step": guide.step,
            "policy": guide.policy,
            "ready": guide.ready,
            "next_step": guide.next_step,
        },
        "failing_senders": [
            {k: v for k, v in _sender(s, None).items() if k != "hostname"} for s in failing.items
        ],
        "dns_problems": [
            _check(check, value=check.check_type != DnsCheckType.DKIM)
            for check in (dmarc, health.spf, *health.dkim)
            if check is not None and (check.status != DnsCheckStatus.VALID or check.findings)
        ],
        "tls_failed_sessions": tls.failed_sessions if tls.reports else None,
    }
    return facts, before


def _numbers(domain: DomainReportingStatus, before: MessageSummary | None) -> str:
    """The line each domain gets from the reports themselves, above what the AI wrote."""
    line = f"{domain.messages:,} messages, {domain.dmarc_pass / domain.messages:.1%} passed DMARC"
    if before and before.dmarc_pass_rate is not None:
        line += f" ({before.dmarc_pass_rate:.1%} the month before)"
    policy = f"p={domain.dmarc_policy}" if domain.dmarc_policy else "no DMARC record found"
    return f"{line}. Policy: {policy}."


def _send_summary(
    db: Session,
    settings: AiSettings,
    first: date,
    now: datetime,
    send: Callable[[OutgoingEmail], None],
    make_client: ai_service.AiClientFactory,
    limiter: RateLimiter,
) -> int | None:
    """Email one organization's summary of the month that starts on `first` to its owners
    and admins: the number of emails sent, or None to try again next run."""
    org = db.get_one(Organization, settings.organization_id)
    today = now.date()
    current, previous = _months(db, org.id, first, today)
    reported = [d for d in analytics_service.overview(db, current).domains if d.messages]
    if not reported:
        return 0  # no reports that month: no email
    reported.sort(key=lambda d: d.messages, reverse=True)
    shown = reported[:SUMMARY_DOMAINS]
    facts, numbers = [], []
    for domain in shown:
        domain_facts, before = _month_facts(db, org.id, domain, current, previous, today)
        facts.append(domain_facts)
        numbers.append(_numbers(domain, before))

    answer: insights.MonthlySummary | None = None
    note = AI_WROTE
    try:
        answer, _, _ = ai_service.run_for_organization(
            db,
            settings,
            lambda client: insights.explain(
                client,
                insights.MONTHLY_PROMPT,
                {"month": f"{first:%B %Y}", "period": current.period, "domains": facts},
                insights.MonthlySummary,
            ),
            make_client=make_client,
            limiter=limiter,
            now=now,
        )
    except UnavailableError:
        if now.day < SUMMARY_DAYS:
            return None  # the provider is busy
        note = "AI couldn't summarize this month: the AI provider was busy."
    except ServiceError as exc:  # no key, no allowance left, or the provider's answer
        note = f"AI couldn't summarize this month. {exc}"

    notes = {}
    if answer is not None:  # only the domains it was asked about
        names = {d.domain_name for d in shown}
        notes = {
            n.domain.strip().lower(): n.summary
            for n in answer.domains
            if n.domain.strip().lower() in names
        }
    lines = [f"DMARC reports for {org.name}, {first:%B %Y}"]
    if answer is not None:
        lines += ["", answer.headline]
    for domain, line in zip(shown, numbers, strict=True):
        lines += ["", domain.domain_name, line]
        if domain.domain_name in notes:
            lines.append(notes[domain.domain_name])
    if len(reported) > len(shown):
        lines += ["", f"{len(reported) - len(shown)} more domains had reports."]
    if answer is not None and answer.actions:
        lines += ["", "What to do:", *(f"- {action}" for action in answer.actions)]
    lines += ["", note]

    recipients = db.scalars(
        select(User.email)
        .join(OrganizationMember, OrganizationMember.user_id == User.id)
        .where(
            OrganizationMember.organization_id == org.id,
            OrganizationMember.role.in_((MemberRole.OWNER, MemberRole.ADMIN)),
            User.is_active,
        )
    ).all()
    for to in recipients:
        send(monthly_summary_email(to, org.name, first, "\n".join(lines)))
    return len(recipients)


def send_monthly_summaries(
    sessions: sessionmaker[Session],
    send: Callable[[OutgoingEmail], None],
    *,
    make_client: ai_service.AiClientFactory = providers.client_for,
    limiter: RateLimiter | None = None,
    now: datetime | None = None,
) -> int:
    """In the first SUMMARY_DAYS days of a month, email last month's summary to each
    organization that asked for one, once: up to SUMMARIES_PER_RUN organizations a run, one
    run at a time. A busy provider is tried again each run until the last of those days,
    then the numbers go out alone. Returns the number of emails sent."""
    now = now or datetime.now(UTC)
    if now.day > SUMMARY_DAYS:
        return 0
    first = (now.date().replace(day=1) - timedelta(days=1)).replace(day=1)
    sent = 0
    with one_run(sessions, SUMMARY_RUN) as db:
        if db is None:
            return 0  # another run is going
        due = db.scalars(
            select(AiSettings)
            .join(Organization, Organization.id == AiSettings.organization_id)
            .where(
                AiSettings.enabled,
                AiSettings.monthly_summary,
                Organization.status == OrganizationStatus.ACTIVE,
                or_(
                    AiSettings.monthly_summary_sent_for.is_(None),
                    AiSettings.monthly_summary_sent_for < first,
                ),
            )
            .order_by(func.random())  # those waiting on a busy provider don't hold up the rest
            .limit(SUMMARIES_PER_RUN)
        ).all()
        # shortcut: 20 a run over the first 3 days reaches ~1,400 organizations; past that,
        # queue one task per organization.
        for settings in due:
            org_id = settings.organization_id
            try:
                emails = _send_summary(
                    db, settings, first, now, send, make_client, limiter or get_rate_limiter()
                )
            except Exception:  # one organization's failure mustn't stop the others
                logger.exception("Monthly summary failed", extra={"organization_id": org_id})
                db.rollback()
                continue
            if emails is not None:
                settings.monthly_summary_sent_for = first
                db.commit()
                sent += emails
    return sent


# --------------------------------------------------------------------------- questions

QUESTION_CHARS = 2000
ANSWER_CHARS = 6000  # what an answer is cut to, so it fits back in the conversation
RESULT_CHARS = 8000  # each lookup's result, as the model reads it
SENDERS_LISTED = 25


class _NoInput(BaseModel):
    pass


class _PeriodInput(BaseModel):
    domain: str | None = Field(default=None, description="One domain's name; all when left out")
    start: date | None = Field(
        default=None, description="First day, YYYY-MM-DD; 30 days before end when left out"
    )
    end: date | None = Field(default=None, description="Last day, YYYY-MM-DD; today when left out")


class _TrendsInput(_PeriodInput):
    interval: Literal["day", "week"] = Field(default="day", description="week for long periods")


class _SendersInput(_PeriodInput):
    only_failing: bool = Field(default=False, description="Only senders with failing mail")


class _SenderInput(_PeriodInput):
    ip: str = Field(description="The sending IP address")


class _DomainInput(BaseModel):
    domain: str = Field(description="The domain's name")


_TOOLS: dict[str, tuple[str, type[BaseModel]]] = {
    "list_domains": ("The organization's domains, with their status and DMARC policy.", _NoInput),
    "get_summary": (
        "Message totals over a period, for one domain or all of them: DMARC, DKIM and SPF "
        "passes and fails.",
        _PeriodInput,
    ),
    "get_trends": ("Message totals for each day or week of a period.", _TrendsInput),
    "list_senders": (
        f"The {SENDERS_LISTED} sending IPs with the most mail over a period, the busiest first, "
        "with their names and pass counts.",
        _SendersInput,
    ),
    "get_sender": (
        "One sending IP over a period: its name, totals, the From domains it sent as, the "
        "mailbox providers that reported it, and the domains its DKIM and SPF passed or "
        "failed for.",
        _SenderInput,
    ),
    "get_domain_health": (
        "A domain's latest DMARC, SPF and DKIM DNS checks with any problems found, and the "
        "guide to its next DMARC policy step.",
        _DomainInput,
    ),
    "get_tls_summary": (
        "TLS reports over a period: successful and failed connections to the mail servers, "
        "and why they failed.",
        _PeriodInput,
    ),
}
TOOLS = [
    providers.Tool(name, description, providers.json_schema(model))
    for name, (description, model) in _TOOLS.items()
]


def _plain(value: Any) -> Any:
    return value.model_dump(mode="json") if isinstance(value, BaseModel) else str(value)


class _Lookups:
    """Read-only lookups for one question. The organization is the asker's, never the
    model's to choose: domains are named, and looked up in that organization only."""

    def __init__(self, db: Session, organization_id: uuid.UUID, today: date) -> None:
        self.db, self.org_id, self.today = db, organization_id, today
        self.domains = {d.domain_name: d for d in domain_service.list_domains(db, organization_id)}

    def run(self, name: str, arguments: dict[str, Any]) -> str:
        if name not in _TOOLS:
            raise providers.ToolError(f"There is no tool named {name}.")
        try:
            result = getattr(self, name)(_TOOLS[name][1].model_validate(arguments))
        except pydantic.ValidationError as exc:
            raise providers.ToolError(
                "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
            ) from exc
        except ServiceError as exc:  # a bad IP, dates the wrong way round, too long a period
            raise providers.ToolError(str(exc)) from exc
        text = json.dumps(result, default=_plain, separators=(",", ":"), ensure_ascii=False)
        if len(text) > RESULT_CHARS:
            return text[:RESULT_CHARS] + "… (cut short: ask for a shorter period or fewer items)"
        return text

    def _domain_id(self, name: str) -> uuid.UUID:
        domain = self.domains.get(name.strip().lower().rstrip("."))
        if domain is None:
            raise providers.ToolError(
                f"There is no domain named {name!r} here: list_domains names them all."
            )
        return domain.id

    def _scope(self, args: _PeriodInput) -> Scope:
        return analytics_service.make_scope(
            self.db,
            self.org_id,
            start=args.start,
            end=args.end,
            domain_id=self._domain_id(args.domain) if args.domain else None,
            today=self.today,
        )

    def list_domains(self, _: _NoInput) -> Any:
        return [
            {"domain": d.domain_name, "status": d.status, "dmarc_policy": d.dmarc_policy}
            for d in self.domains.values()
        ]

    def get_summary(self, args: _PeriodInput) -> Any:
        scope = self._scope(args)
        return {
            "period": scope.period,
            "totals": _totals(analytics_service.summary(self.db, scope)),
        }

    def get_trends(self, args: _TrendsInput) -> Any:
        return analytics_service.trends(self.db, self._scope(args), interval=args.interval)

    def list_senders(self, args: _SendersInput) -> Any:
        scope = self._scope(args)
        page = analytics_service.list_sources(
            self.db, scope, page=1, page_size=SENDERS_LISTED, only_failing=args.only_failing
        )
        return {
            "period": scope.period,
            "senders": [_sender(s, None) for s in page.items],
            "not_listed": max(page.total - len(page.items), 0),
        }

    def get_sender(self, args: _SenderInput) -> Any:
        return _source(self.db, self._scope(args), args.ip)

    def get_domain_health(self, args: _DomainInput) -> Any:
        domain_id = self._domain_id(args.domain)
        return {
            "dns": _dns(self.db, self.org_id, domain_id),
            "policy_guide": _guide(self.db, self.org_id, domain_id, self.today),
        }

    def get_tls_summary(self, args: _PeriodInput) -> Any:
        scope = self._scope(args)
        return {"period": scope.period, "tls": _tls(self.db, scope)}


def ask(
    db: Session,
    ctx: OrgContext,
    messages: list[ChatMessage],
    *,
    make_client: ai_service.AiClientFactory = providers.client_for,
    limiter: RateLimiter | None = None,
    today: date | None = None,
) -> str:
    """The answer to the last question of a conversation, from the organization's own data.
    Nothing is stored: the conversation comes whole with each question."""
    if any(m.role != ("user" if i % 2 == 0 else "assistant") for i, m in enumerate(messages)):
        raise ValidationError("The conversation must take turns, starting with a question.")
    if messages[-1].role != "user":
        raise ValidationError("The conversation must end with a question.")
    if any(m.role == "user" and len(m.content) > QUESTION_CHARS for m in messages):
        raise ValidationError(f"A question can be at most {QUESTION_CHARS:,} characters.")
    today = today or datetime.now(UTC).date()
    lookups = _Lookups(db, ctx.organization.id, today)
    system = insights.ask_prompt(today, sorted(lookups.domains))
    history = [{"role": m.role, "content": m.content} for m in messages]
    answer, _, _ = ai_service.run_for_member(
        db,
        ctx,
        lambda client: client.chat(system, history, TOOLS, lookups.run),
        make_client=make_client,
        limiter=limiter,
    )
    return answer if len(answer) <= ANSWER_CHARS else answer[: ANSWER_CHARS - 1] + "…"
