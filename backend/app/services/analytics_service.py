"""Tenant-scoped DMARC analytics (plan §9 "Reports and analytics", Phase 6).

Counting rules (Phase 6 acceptance criteria):
- Everything is weighted by message_count, never by record-row count.
- DMARC pass = dmarc_records.derived_dmarc_pass (aligned DKIM OR aligned SPF, decided at
  parse time). A message that passed both is counted once.
- "Aligned" SPF/DKIM = the reporter's <policy_evaluated> result. "Raw" = at least one
  <auth_results> pass for that method (EXISTS, so several results on one record still
  count that record's messages once).
- Period: a report belongs to the period when its date_begin falls inside it (UTC days).

Every query filters on the caller's organization_id; a domain or report of another
tenant raises NotFoundError, exactly like a missing one.
"""

import ipaddress
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import (
    ColumnElement,
    Date,
    Select,
    and_,
    case,
    cast,
    distinct,
    func,
    select,
    union_all,
)
from sqlalchemy.orm import Session

from app.database.models import (
    Attachment,
    AuthResult,
    DmarcRecord,
    DmarcReport,
    Domain,
    EmailIngestion,
    ProcessingJob,
    ReportingEndpoint,
    SenderName,
    TlsReport,
)
from app.database.models.enums import (
    AuthMethod,
    Disposition,
    IngestionStatus,
    PolicyEvalResult,
)
from app.schemas.analytics import (
    AuthResultOut,
    Breakdown,
    DomainReportingStatus,
    IngestionAttachmentOut,
    IngestionLogOut,
    MessageSummary,
    OverrideReason,
    Overview,
    Page,
    Period,
    PolicyPublished,
    RecordOut,
    ReportDetail,
    ReportListItem,
    SenderOut,
    SourceDetail,
    SourceRecordOut,
    SourceSummary,
    TrendPoint,
    Trends,
)
from app.services import billing_service, domain_service
from app.services.errors import NotFoundError, ValidationError

DEFAULT_PERIOD_DAYS = 30
MAX_PERIOD_DAYS = 366
MAX_PAGE_SIZE = 100


# --------------------------------------------------------------------------- scope


@dataclass(frozen=True)
class Scope:
    organization_id: uuid.UUID
    start: datetime  # inclusive, UTC midnight
    end: datetime  # exclusive, UTC midnight
    domain_id: uuid.UUID | None = None

    @property
    def period(self) -> Period:
        return Period(start=self.start.date(), end=(self.end - timedelta(days=1)).date())


def make_scope(
    db: Session,
    organization_id: uuid.UUID,
    *,
    start: date | None = None,
    end: date | None = None,
    domain_id: uuid.UUID | None = None,
    today: date | None = None,
) -> Scope:
    end_day = end or today or datetime.now(UTC).date()
    start_day = start or end_day - timedelta(days=DEFAULT_PERIOD_DAYS - 1)
    if start_day > end_day:
        raise ValidationError("The start date must not be after the end date.")
    # Clamp to the plan's history window BEFORE the length check: an old bookmarked
    # range should show what the plan covers, not be refused for being too long.
    retention = billing_service.limits_for(db, organization_id).history_retention_days
    if retention is not None:
        earliest = (today or datetime.now(UTC).date()) - timedelta(days=retention - 1)
        start_day = min(max(start_day, earliest), end_day)
    if (end_day - start_day).days + 1 > MAX_PERIOD_DAYS:
        raise ValidationError(f"The period can be at most {MAX_PERIOD_DAYS} days.")
    if domain_id is not None:
        domain_service.get_domain(db, organization_id, domain_id)  # 404 for other tenants
    return Scope(
        organization_id=organization_id,
        start=datetime.combine(start_day, time.min, tzinfo=UTC),
        end=datetime.combine(end_day + timedelta(days=1), time.min, tzinfo=UTC),
        domain_id=domain_id,
    )


def _page_args(page: int, page_size: int) -> tuple[int, int]:
    if page < 1 or not 1 <= page_size <= MAX_PAGE_SIZE:
        raise ValidationError(f"page must be >= 1 and page_size 1-{MAX_PAGE_SIZE}.")
    return page_size, (page - 1) * page_size


# --------------------------------------------------------------------------- metrics


def _sum_if(condition: ColumnElement[bool]) -> ColumnElement[Any]:
    return func.coalesce(func.sum(case((condition, DmarcRecord.message_count), else_=0)), 0)


def _raw_pass(method: AuthMethod) -> ColumnElement[bool]:
    column = DmarcRecord.dkim_raw_pass if method == AuthMethod.DKIM else DmarcRecord.spf_raw_pass
    return column.is_(True)


_MESSAGES = func.coalesce(func.sum(DmarcRecord.message_count), 0)
_PASS = _sum_if(DmarcRecord.derived_dmarc_pass.is_(True))
_DKIM_ALIGNED = _sum_if(DmarcRecord.eval_dkim == PolicyEvalResult.PASS)
_SPF_ALIGNED = _sum_if(DmarcRecord.eval_spf == PolicyEvalResult.PASS)


def _metric_columns() -> list[Any]:
    return [
        _MESSAGES.label("messages"),
        _PASS.label("dmarc_pass"),
        _DKIM_ALIGNED.label("dkim_aligned_pass"),
        _SPF_ALIGNED.label("spf_aligned_pass"),
        _sum_if(
            and_(
                DmarcRecord.eval_dkim == PolicyEvalResult.PASS,
                DmarcRecord.eval_spf == PolicyEvalResult.PASS,
            )
        ).label("both_aligned_pass"),
        _sum_if(_raw_pass(AuthMethod.DKIM)).label("dkim_raw_pass"),
        _sum_if(_raw_pass(AuthMethod.SPF)).label("spf_raw_pass"),
        _sum_if(DmarcRecord.disposition == Disposition.NONE).label("disposition_none"),
        _sum_if(DmarcRecord.disposition == Disposition.QUARANTINE).label("disposition_quarantine"),
        _sum_if(DmarcRecord.disposition == Disposition.REJECT).label("disposition_reject"),
    ]


def _rate(passed: int, total: int) -> float | None:
    return round(passed / total, 4) if total else None


def _summary(row: Any) -> MessageSummary:
    m = row._mapping
    messages, passed = int(m["messages"]), int(m["dmarc_pass"])
    return MessageSummary(
        messages=messages,
        dmarc_pass=passed,
        dmarc_fail=messages - passed,
        dmarc_pass_rate=_rate(passed, messages),
        dkim_aligned_pass=int(m["dkim_aligned_pass"]),
        spf_aligned_pass=int(m["spf_aligned_pass"]),
        both_aligned_pass=int(m["both_aligned_pass"]),
        dkim_raw_pass=int(m["dkim_raw_pass"]),
        spf_raw_pass=int(m["spf_raw_pass"]),
        disposition_none=int(m["disposition_none"]),
        disposition_quarantine=int(m["disposition_quarantine"]),
        disposition_reject=int(m["disposition_reject"]),
    )


def _report_join() -> ColumnElement[bool]:
    return and_(
        DmarcReport.organization_id == DmarcRecord.organization_id,
        DmarcReport.id == DmarcRecord.report_id,
    )


def _domain_join() -> ColumnElement[bool]:
    return and_(
        Domain.organization_id == DmarcReport.organization_id,
        Domain.id == DmarcReport.domain_id,
    )


def _report_filters(scope: Scope) -> list[ColumnElement[bool]]:
    filters = [
        DmarcReport.organization_id == scope.organization_id,
        DmarcReport.date_begin >= scope.start,
        DmarcReport.date_begin < scope.end,
    ]
    if scope.domain_id is not None:
        filters.append(DmarcReport.domain_id == scope.domain_id)
    return filters


def _records(scope: Scope, *columns: Any) -> Select[Any]:
    """Records of reports in the scope, joined tenant-safely to their report."""
    return (
        select(*columns)
        .select_from(DmarcRecord)
        .join(DmarcReport, _report_join())
        .where(DmarcRecord.organization_id == scope.organization_id, *_report_filters(scope))
    )


# --------------------------------------------------------------------------- overview / trends


def summary(db: Session, scope: Scope) -> MessageSummary:
    return _summary(db.execute(_records(scope, *_metric_columns())).one())


def _domain_statuses(db: Session, scope: Scope) -> list[DomainReportingStatus]:
    per_domain = {
        row.domain_id: row
        for row in db.execute(
            _records(
                scope, DmarcReport.domain_id, _MESSAGES.label("messages"), _PASS.label("dmarc_pass")
            ).group_by(DmarcReport.domain_id)
        )
    }
    last_report = dict(
        db.execute(
            select(DmarcReport.domain_id, func.max(DmarcReport.date_end))
            .where(DmarcReport.organization_id == scope.organization_id)
            .group_by(DmarcReport.domain_id)
        ).all()
    )
    result = []
    for domain in domain_service.list_domains(db, scope.organization_id):
        if scope.domain_id is not None and domain.id != scope.domain_id:
            continue
        stats = per_domain.get(domain.id)
        result.append(
            DomainReportingStatus(
                id=domain.id,
                domain_name=domain.domain_name,
                status=domain.status,
                dmarc_policy=domain.dmarc_policy,
                dns_checked_at=domain.dns_checked_at,
                reports_received=domain.id in last_report,
                last_report_at=last_report.get(domain.id),
                messages=int(stats.messages) if stats else 0,
                dmarc_pass=int(stats.dmarc_pass) if stats else 0,
            )
        )
    return result


def overview(db: Session, scope: Scope) -> Overview:
    report_count = db.scalar(
        select(func.count()).select_from(DmarcReport).where(*_report_filters(scope))
    )
    return Overview(
        period=scope.period,
        domain_id=scope.domain_id,
        summary=summary(db, scope),
        reports=report_count or 0,
        domains=_domain_statuses(db, scope),
        recent_reports=list_reports(db, scope, page=1, page_size=5).items,
        top_sources=list_sources(db, scope, page=1, page_size=5).items,
    )


def trends(db: Session, scope: Scope, *, interval: str = "day") -> Trends:
    if interval not in ("day", "week"):
        raise ValidationError("interval must be 'day' or 'week'.")
    utc_day = func.timezone("UTC", DmarcReport.date_begin)
    bucket = cast(func.date_trunc(interval, utc_day), Date).label("bucket")
    rows = {
        row.bucket: row
        for row in db.execute(
            _records(
                scope,
                bucket,
                _MESSAGES.label("messages"),
                _PASS.label("dmarc_pass"),
                _DKIM_ALIGNED.label("dkim"),
                _SPF_ALIGNED.label("spf"),
            ).group_by(bucket)
        )
    }
    step = timedelta(days=1 if interval == "day" else 7)
    current = scope.start.date()
    if interval == "week":
        current -= timedelta(days=current.weekday())  # ISO week starts on Monday
    points = []
    while current < scope.end.date():
        row = rows.get(current)
        messages = int(row.messages) if row else 0
        passed = int(row.dmarc_pass) if row else 0
        points.append(
            TrendPoint(
                date=current,
                messages=messages,
                dmarc_pass=passed,
                dmarc_fail=messages - passed,
                dkim_aligned_pass=int(row.dkim) if row else 0,
                spf_aligned_pass=int(row.spf) if row else 0,
            )
        )
        current += step
    return Trends(period=scope.period, interval=interval, points=points)


# --------------------------------------------------------------------------- reports


def list_reports(db: Session, scope: Scope, *, page: int, page_size: int) -> Page[ReportListItem]:
    limit, offset = _page_args(page, page_size)
    filters = _report_filters(scope)
    total = db.scalar(select(func.count()).select_from(DmarcReport).where(*filters)) or 0
    rows = db.execute(
        select(DmarcReport, Domain.domain_name)
        .join(Domain, _domain_join())
        .where(*filters)
        .order_by(DmarcReport.date_begin.desc(), DmarcReport.id)
        .limit(limit)
        .offset(offset)
    ).all()
    stats = _report_stats(db, scope.organization_id, [report.id for report, _ in rows])
    items = []
    for report, domain_name in rows:
        records, messages, passed = stats.get(report.id, (0, 0, 0))
        items.append(
            ReportListItem(
                id=report.id,
                domain_id=report.domain_id,
                domain_name=domain_name,
                reporter_org=report.reporter_org,
                external_report_id=report.external_report_id,
                date_begin=report.date_begin,
                date_end=report.date_end,
                policy_p=report.policy_p,
                records=records,
                messages=messages,
                dmarc_pass=passed,
                dmarc_fail=messages - passed,
            )
        )
    return Page(items=items, total=total, page=page, page_size=page_size)


def _report_stats(
    db: Session, organization_id: uuid.UUID, report_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, tuple[int, int, int]]:
    if not report_ids:
        return {}
    rows = db.execute(
        select(DmarcRecord.report_id, func.count(), _MESSAGES, _PASS)
        .where(
            DmarcRecord.organization_id == organization_id,
            DmarcRecord.report_id.in_(report_ids),
        )
        .group_by(DmarcRecord.report_id)
    )
    return {rid: (int(n), int(m), int(p)) for rid, n, m, p in rows}


def _auth_results(
    db: Session, organization_id: uuid.UUID, record_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[AuthResultOut]]:
    grouped: dict[uuid.UUID, list[AuthResultOut]] = {rid: [] for rid in record_ids}
    if not record_ids:
        return grouped
    rows = db.scalars(
        select(AuthResult)
        .where(AuthResult.organization_id == organization_id, AuthResult.record_id.in_(record_ids))
        .order_by(AuthResult.method, AuthResult.domain)
    )
    for result in rows:
        grouped[result.record_id].append(
            AuthResultOut(
                method=result.method,
                domain=result.domain,
                result=result.result,
                selector=result.selector,
                scope=result.scope,
                human_result=result.human_result,
                aligned=result.aligned,
            )
        )
    return grouped


def _record_out(record: DmarcRecord, auth: list[AuthResultOut]) -> dict[str, Any]:
    return {
        "id": record.id,
        "source_ip": str(record.source_ip),
        "message_count": record.message_count,
        "header_from": record.header_from,
        "envelope_from": record.envelope_from,
        "envelope_to": record.envelope_to,
        "disposition": record.disposition,
        "eval_dkim": record.eval_dkim,
        "eval_spf": record.eval_spf,
        "dmarc_pass": record.derived_dmarc_pass,
        "override_reasons": [OverrideReason(**r) for r in record.override_reasons or []],
        "auth_results": auth,
    }


def get_report(
    db: Session, organization_id: uuid.UUID, report_id: uuid.UUID, *, page: int, page_size: int
) -> ReportDetail:
    limit, offset = _page_args(page, page_size)
    row = db.execute(
        select(DmarcReport, Domain.domain_name)
        .join(Domain, _domain_join())
        .where(DmarcReport.organization_id == organization_id, DmarcReport.id == report_id)
    ).first()
    if row is None:
        raise NotFoundError("Report not found.")
    report, domain_name = row

    in_report = (
        DmarcRecord.organization_id == organization_id,
        DmarcRecord.report_id == report.id,
    )
    report_summary = _summary(db.execute(select(*_metric_columns()).where(*in_report)).one())
    total = db.scalar(select(func.count()).select_from(DmarcRecord).where(*in_report)) or 0
    records = db.scalars(
        select(DmarcRecord)
        .where(*in_report)
        .order_by(DmarcRecord.message_count.desc(), DmarcRecord.id)
        .limit(limit)
        .offset(offset)
    ).all()
    auth = _auth_results(db, organization_id, [r.id for r in records])

    return ReportDetail(
        id=report.id,
        domain_id=report.domain_id,
        domain_name=domain_name,
        reporter_org=report.reporter_org,
        reporter_email=report.reporter_email,
        external_report_id=report.external_report_id,
        date_begin=report.date_begin,
        date_end=report.date_end,
        received_at=report.created_at,
        policy=PolicyPublished(
            domain=report.policy_domain,
            p=report.policy_p,
            sp=report.policy_sp,
            pct=report.policy_pct,
            adkim=report.policy_adkim,
            aspf=report.policy_aspf,
            fo=report.policy_fo,
        ),
        summary=report_summary,
        records=Page(
            items=[RecordOut(**_record_out(r, auth[r.id])) for r in records],
            total=total,
            page=page,
            page_size=page_size,
        ),
    )


# --------------------------------------------------------------------------- sources


def list_sources(
    db: Session, scope: Scope, *, page: int, page_size: int, only_failing: bool = False
) -> Page[SourceSummary]:
    limit, offset = _page_args(page, page_size)
    grouped = _records(
        scope,
        DmarcRecord.source_ip.label("source_ip"),
        _MESSAGES.label("messages"),
        _PASS.label("dmarc_pass"),
        _DKIM_ALIGNED.label("dkim_aligned_pass"),
        _SPF_ALIGNED.label("spf_aligned_pass"),
        func.count(distinct(DmarcReport.id)).label("reports"),
        func.min(DmarcReport.date_begin).label("first_seen"),
        func.max(DmarcReport.date_end).label("last_seen"),
    ).group_by(DmarcRecord.source_ip)
    if only_failing:
        grouped = grouped.having(_MESSAGES > _PASS)
    sub = grouped.subquery()
    total = db.scalar(select(func.count()).select_from(sub)) or 0
    rows = db.execute(
        select(sub, SenderName.name, SenderName.category, SenderName.hostname)
        .outerjoin(SenderName, SenderName.ip == sub.c.source_ip)
        .order_by(sub.c.messages.desc(), sub.c.source_ip)
        .limit(limit)
        .offset(offset)
    )
    items = [
        SourceSummary(
            source_ip=str(row.source_ip),
            sender=SenderOut(name=row.name, category=row.category, hostname=row.hostname),
            messages=int(row.messages),
            dmarc_pass=int(row.dmarc_pass),
            dmarc_fail=int(row.messages) - int(row.dmarc_pass),
            dmarc_pass_rate=_rate(int(row.dmarc_pass), int(row.messages)),
            dkim_aligned_pass=int(row.dkim_aligned_pass),
            spf_aligned_pass=int(row.spf_aligned_pass),
            reports=int(row.reports),
            first_seen=row.first_seen,
            last_seen=row.last_seen,
        )
        for row in rows
    ]
    return Page(items=items, total=total, page=page, page_size=page_size)


def parse_ip(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    try:
        return ipaddress.ip_address(text.strip())
    except ValueError:
        raise ValidationError("Not a valid IP address.") from None


def _breakdown(db: Session, stmt: Select[Any], key: Any) -> list[Breakdown]:
    rows = db.execute(
        stmt.add_columns(key.label("key"), _MESSAGES.label("messages"), _PASS.label("dmarc_pass"))
        .group_by(key)
        .order_by(_MESSAGES.desc(), key)
        .limit(50)
    )
    return [
        Breakdown(
            key=str(r.key),
            messages=int(r.messages),
            dmarc_pass=int(r.dmarc_pass),
            dmarc_fail=int(r.messages) - int(r.dmarc_pass),
        )
        for r in rows
    ]


def auth_breakdown(
    db: Session, scope: Scope, ips: Sequence[str], *, per_method: int = 3
) -> dict[str, list[dict[str, Any]]]:
    """For each IP, the domains its DKIM signatures and SPF checks were for, with the result
    and whether it aligned with the From domain, weighted by message count: the most common
    per_method of each method. This is what tells why a sender's mail fails DMARC."""
    if not ips:
        return {}
    messages = func.sum(DmarcRecord.message_count)
    rows = db.execute(
        _records(
            scope,
            DmarcRecord.source_ip,
            AuthResult.method,
            AuthResult.domain,
            AuthResult.selector,
            AuthResult.result,
            AuthResult.aligned,
            messages.label("messages"),
        )
        .join(
            AuthResult,
            and_(
                AuthResult.organization_id == DmarcRecord.organization_id,
                AuthResult.record_id == DmarcRecord.id,
            ),
        )
        .where(DmarcRecord.source_ip.in_([parse_ip(ip) for ip in ips]))
        .group_by(
            DmarcRecord.source_ip,
            AuthResult.method,
            AuthResult.domain,
            AuthResult.selector,
            AuthResult.result,
            AuthResult.aligned,
        )
        .order_by(messages.desc(), AuthResult.domain)
    ).all()
    out: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        items = out.setdefault(str(row.source_ip), [])
        if sum(item["method"] == row.method for item in items) < per_method:
            items.append(
                {
                    "method": row.method,
                    "domain": row.domain,
                    "selector": row.selector,
                    "result": row.result,
                    "aligned": row.aligned,
                    "messages": int(row.messages),
                }
            )
    return out


def get_source(
    db: Session, scope: Scope, ip_text: str, *, page: int, page_size: int
) -> SourceDetail:
    limit, offset = _page_args(page, page_size)
    ip = parse_ip(ip_text)
    is_ip = DmarcRecord.source_ip == ip

    source_summary = _summary(db.execute(_records(scope, *_metric_columns()).where(is_ip)).one())
    by_header_from = _breakdown(db, _records(scope).where(is_ip), DmarcRecord.header_from)
    by_reporter = _breakdown(db, _records(scope).where(is_ip), DmarcReport.reporter_org)

    total = db.scalar(_records(scope, func.count()).where(is_ip)) or 0
    rows = db.execute(
        _records(
            scope,
            DmarcRecord,
            DmarcReport.id,
            DmarcReport.reporter_org,
            DmarcReport.date_begin,
            DmarcReport.date_end,
            Domain.domain_name,
        )
        .join(Domain, _domain_join())
        .where(is_ip)
        .order_by(DmarcReport.date_begin.desc(), DmarcRecord.message_count.desc(), DmarcRecord.id)
        .limit(limit)
        .offset(offset)
    ).all()
    auth = _auth_results(db, scope.organization_id, [row[0].id for row in rows])
    items = [
        SourceRecordOut(
            **_record_out(record, auth[record.id]),
            report_id=report_id,
            reporter_org=reporter_org,
            domain_name=domain_name,
            date_begin=date_begin,
            date_end=date_end,
        )
        for record, report_id, reporter_org, date_begin, date_end, domain_name in rows
    ]
    named = db.scalar(select(SenderName).where(SenderName.ip == ip))
    return SourceDetail(
        source_ip=str(ip),
        sender=SenderOut(
            name=named.name if named else None,
            category=named.category if named else None,
            hostname=named.hostname if named else None,
        ),
        period=scope.period,
        summary=source_summary,
        header_from=by_header_from,
        reporters=by_reporter,
        records=Page(items=items, total=total, page=page, page_size=page_size),
    )


# --------------------------------------------------------------------------- ingestion logs


def ingestion_logs(
    db: Session,
    organization_id: uuid.UUID,
    *,
    page: int,
    page_size: int,
    status: IngestionStatus | None = None,
) -> Page[IngestionLogOut]:
    """Emails accepted for this organization and what happened to their attachments.

    Unmatched mail has no tenant and is never visible to customers.
    """
    limit, offset = _page_args(page, page_size)
    filters: list[ColumnElement[bool]] = [EmailIngestion.organization_id == organization_id]
    if status is not None:
        filters.append(EmailIngestion.status == status)

    total = db.scalar(select(func.count()).select_from(EmailIngestion).where(*filters)) or 0
    rows = db.execute(
        select(EmailIngestion, Domain.domain_name)
        .outerjoin(
            ReportingEndpoint,
            and_(
                ReportingEndpoint.organization_id == EmailIngestion.organization_id,
                ReportingEndpoint.id == EmailIngestion.reporting_endpoint_id,
            ),
        )
        .outerjoin(
            Domain,
            and_(
                Domain.organization_id == ReportingEndpoint.organization_id,
                Domain.id == ReportingEndpoint.domain_id,
            ),
        )
        .where(*filters)
        .order_by(EmailIngestion.created_at.desc(), EmailIngestion.id)
        .limit(limit)
        .offset(offset)
    ).all()

    ingestion_ids = [ingestion.id for ingestion, _ in rows]
    attachments: dict[uuid.UUID, list[IngestionAttachmentOut]] = {i: [] for i in ingestion_ids}
    if ingestion_ids:
        report_attachments = union_all(
            select(DmarcReport.attachment_id).where(DmarcReport.organization_id == organization_id),
            select(TlsReport.attachment_id).where(TlsReport.organization_id == organization_id),
        ).subquery()
        reports_per_attachment = (
            select(report_attachments.c.attachment_id, func.count().label("reports"))
            .group_by(report_attachments.c.attachment_id)
            .subquery()
        )
        attachment_rows = db.execute(
            select(
                Attachment,
                ProcessingJob.status,
                ProcessingJob.error_code,
                reports_per_attachment.c.reports,
            )
            .outerjoin(
                ProcessingJob,
                and_(
                    ProcessingJob.organization_id == Attachment.organization_id,
                    ProcessingJob.attachment_id == Attachment.id,
                ),
            )
            .outerjoin(
                reports_per_attachment, reports_per_attachment.c.attachment_id == Attachment.id
            )
            .where(
                Attachment.organization_id == organization_id,
                Attachment.ingestion_id.in_(ingestion_ids),
            )
            .order_by(Attachment.created_at)
        )
        for attachment, job_status, job_error, reports in attachment_rows:
            attachments[attachment.ingestion_id].append(
                IngestionAttachmentOut(
                    filename=attachment.filename,
                    size_bytes=attachment.size_bytes,
                    detected_type=attachment.detected_type,
                    status=attachment.status,
                    rejection_reason=attachment.rejection_reason,
                    job_status=job_status,
                    job_error_code=job_error,
                    reports=int(reports or 0),
                )
            )

    items = [
        IngestionLogOut(
            id=ingestion.id,
            received_at=ingestion.created_at,
            message_date=ingestion.received_at,
            sender=ingestion.sender,
            domain_name=domain_name,
            status=ingestion.status,
            error_code=ingestion.error_code,
            attachments=attachments[ingestion.id],
        )
        for ingestion, domain_name in rows
    ]
    return Page(items=items, total=total, page=page, page_size=page_size)
