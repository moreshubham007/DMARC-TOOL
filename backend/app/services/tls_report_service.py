"""Tenant-scoped SMTP TLS report analytics (TLS-RPT).

Same rules as analytics_service: every query filters on the caller's organization, a
report belongs to the period when its date_begin falls inside it, and lists are paged.
Sessions are summed as reported; a session is one SMTP connection attempt.
"""

from typing import Any

from sqlalchemy import BigInteger, ColumnElement, and_, column, func, select, true
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from app.database.models import Domain, TlsReport
from app.schemas.analytics import Page, TlsFailure, TlsReportListItem, TlsSummary
from app.services.analytics_service import Scope, _page_args

MAX_FAILURE_ROWS = 20


def _filters(scope: Scope) -> list[ColumnElement[bool]]:
    filters = [
        TlsReport.organization_id == scope.organization_id,
        TlsReport.date_begin >= scope.start,
        TlsReport.date_begin < scope.end,
    ]
    if scope.domain_id is not None:
        filters.append(TlsReport.domain_id == scope.domain_id)
    return filters


def _failures(db: Session, scope: Scope) -> list[TlsFailure]:
    """Failed sessions by failure type and receiving MX host, largest first.

    Each report's policies[].failure_details[] are unnested in SQL, so the work stays in
    the database and the result is capped however many reports the period holds.
    """
    policy = (
        func.jsonb_array_elements(TlsReport.policies)
        .table_valued(column("value", JSONB))
        .lateral("policy")
    )
    detail = (
        func.jsonb_array_elements(policy.c.value["failure_details"])
        .table_valued(column("value", JSONB))
        .lateral("detail")
    )
    result_type = detail.c.value["result_type"].astext
    mx_host = detail.c.value["receiving_mx_hostname"].astext
    sessions = func.sum(detail.c.value["failed_session_count"].astext.cast(BigInteger))
    rows = db.execute(
        select(result_type, mx_host, sessions)
        .select_from(TlsReport)
        .join(policy, true())
        .join(detail, true())
        .where(*_filters(scope))
        .group_by(result_type, mx_host)
        .order_by(sessions.desc(), result_type, mx_host)
        .limit(MAX_FAILURE_ROWS)
    ).all()
    return [
        TlsFailure(result_type=kind, receiving_mx_hostname=host, sessions=count)
        for kind, host, count in rows
    ]


def summary(db: Session, scope: Scope) -> TlsSummary:
    reports, successful, failed = db.execute(
        select(
            func.count(),
            func.coalesce(func.sum(TlsReport.successful_sessions), 0),
            func.coalesce(func.sum(TlsReport.failed_sessions), 0),
        ).where(*_filters(scope))
    ).one()
    return TlsSummary(
        period=scope.period,
        reports=reports,
        successful_sessions=successful,
        failed_sessions=failed,
        failures=_failures(db, scope) if failed else [],
    )


def _policy_types(policies: list[dict[str, Any]]) -> list[str]:
    return sorted({str(p.get("policy_type")) for p in policies})


def list_reports(
    db: Session, scope: Scope, *, page: int, page_size: int
) -> Page[TlsReportListItem]:
    limit, offset = _page_args(page, page_size)
    filters = _filters(scope)
    total = db.scalar(select(func.count()).select_from(TlsReport).where(*filters)) or 0
    rows = db.execute(
        select(TlsReport, Domain.domain_name)
        .join(
            Domain,
            and_(
                Domain.organization_id == TlsReport.organization_id,
                Domain.id == TlsReport.domain_id,
            ),
        )
        .where(*filters)
        .order_by(TlsReport.date_begin.desc(), TlsReport.id)
        .limit(limit)
        .offset(offset)
    ).all()
    items = [
        TlsReportListItem(
            id=report.id,
            domain_id=report.domain_id,
            domain_name=domain_name,
            reporter_org=report.reporter_org,
            external_report_id=report.external_report_id,
            date_begin=report.date_begin,
            date_end=report.date_end,
            policy_types=_policy_types(report.policies),
            successful_sessions=report.successful_sessions,
            failed_sessions=report.failed_sessions,
        )
        for report, domain_name in rows
    ]
    return Page(items=items, total=total, page=page, page_size=page_size)
