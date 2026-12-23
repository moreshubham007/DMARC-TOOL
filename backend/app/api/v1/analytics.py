"""Reports and analytics endpoints (plan §9). Read-only; every role may use them.

Common query parameters:
- start, end: inclusive UTC days (YYYY-MM-DD). Default: the last 30 days. Max 366 days.
- domain_id: limit to one domain of the current organization (404 if not yours).
- page, page_size: pagination (page_size max 100). Lists are never unbounded.
"""

import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query

from app.api.deps import DbSession, require
from app.database.models.enums import IngestionStatus
from app.schemas.analytics import (
    IngestionLogOut,
    Overview,
    Page,
    ReportDetail,
    ReportListItem,
    SourceDetail,
    SourceSummary,
    TlsReportListItem,
    TlsSummary,
    Trends,
)
from app.services import analytics_service as analytics
from app.services import tls_report_service
from app.services.analytics_service import Scope
from app.services.org_service import OrgContext
from app.services.permissions import Permission

router = APIRouter(tags=["analytics"])

Reader = Annotated[OrgContext, Depends(require(Permission.REPORTS_VIEW))]
PageNo = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=analytics.MAX_PAGE_SIZE)]


def get_scope(
    ctx: Reader,
    db: DbSession,
    start: date | None = None,
    end: date | None = None,
    domain_id: uuid.UUID | None = None,
) -> Scope:
    return analytics.make_scope(db, ctx.organization.id, start=start, end=end, domain_id=domain_id)


ScopeDep = Annotated[Scope, Depends(get_scope)]


@router.get("/dashboard/overview", response_model=Overview)
def dashboard_overview(scope: ScopeDep, db: DbSession) -> Overview:
    return analytics.overview(db, scope)


@router.get("/analytics/trends", response_model=Trends)
def analytics_trends(
    scope: ScopeDep, db: DbSession, interval: Literal["day", "week"] = "day"
) -> Trends:
    return analytics.trends(db, scope, interval=interval)


@router.get("/reports", response_model=Page[ReportListItem])
def list_reports(
    scope: ScopeDep, db: DbSession, page: PageNo = 1, page_size: PageSize = 25
) -> Page[ReportListItem]:
    return analytics.list_reports(db, scope, page=page, page_size=page_size)


@router.get("/reports/{report_id}", response_model=ReportDetail)
def get_report(
    report_id: uuid.UUID,
    ctx: Reader,
    db: DbSession,
    page: PageNo = 1,
    page_size: PageSize = 50,
) -> ReportDetail:
    return analytics.get_report(db, ctx.organization.id, report_id, page=page, page_size=page_size)


@router.get("/sources", response_model=Page[SourceSummary])
def list_sources(
    scope: ScopeDep,
    db: DbSession,
    page: PageNo = 1,
    page_size: PageSize = 25,
    only_failing: bool = False,
) -> Page[SourceSummary]:
    return analytics.list_sources(
        db, scope, page=page, page_size=page_size, only_failing=only_failing
    )


@router.get("/sources/{ip}", response_model=SourceDetail)
def get_source(
    ip: str, scope: ScopeDep, db: DbSession, page: PageNo = 1, page_size: PageSize = 25
) -> SourceDetail:
    return analytics.get_source(db, scope, ip, page=page, page_size=page_size)


@router.get("/tls-reports/summary", response_model=TlsSummary)
def tls_summary(scope: ScopeDep, db: DbSession) -> TlsSummary:
    return tls_report_service.summary(db, scope)


@router.get("/tls-reports", response_model=Page[TlsReportListItem])
def list_tls_reports(
    scope: ScopeDep, db: DbSession, page: PageNo = 1, page_size: PageSize = 25
) -> Page[TlsReportListItem]:
    return tls_report_service.list_reports(db, scope, page=page, page_size=page_size)


@router.get("/ingestion/logs", response_model=Page[IngestionLogOut])
def ingestion_logs(
    ctx: Reader,
    db: DbSession,
    page: PageNo = 1,
    page_size: PageSize = 25,
    status: IngestionStatus | None = None,
) -> Page[IngestionLogOut]:
    return analytics.ingestion_logs(
        db, ctx.organization.id, page=page, page_size=page_size, status=status
    )
