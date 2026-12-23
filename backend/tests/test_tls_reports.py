"""SMTP TLS reports (TLS-RPT) end to end: email -> collector -> parse job -> tls_reports,
then the analytics that read them. Real PostgreSQL, same harness as the DMARC pipeline."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from app.database.models import EmailIngestion, TlsReport
from app.database.models.enums import IngestionStatus
from app.parser.adapter import ParseErrorCode
from app.services import domain_service, tls_report_service
from app.services.analytics_service import Scope
from app.services.domain_service import DomainCreated
from app.services.report_processing import JobOutcome
from tests.helpers import gzip_bytes
from tests.test_report_processing import Pipeline, Sessions

pytestmark = pytest.mark.integration

FIXTURE = Path(__file__).parent / "fixtures" / "reports" / "google-tlsrpt.json"
GZIP_TYPE = "application/tlsrpt+gzip"


def tls_report(**changes: Any) -> dict[str, Any]:
    report: dict[str, Any] = json.loads(FIXTURE.read_text())
    report.update(changes)
    return report


def deliver(pipeline: Pipeline, to: DomainCreated, report: dict[str, Any]) -> list[Any]:
    data = gzip_bytes(json.dumps(report).encode())
    return pipeline.deliver(to, "google.com!acme.example!1!2.json.gz", GZIP_TYPE, data)


def december(org: DomainCreated, *, domain: bool = False) -> Scope:
    return Scope(
        organization_id=org.domain.organization_id,
        start=datetime(2026, 12, 1, tzinfo=UTC),
        end=datetime(2027, 1, 1, tzinfo=UTC),
        domain_id=org.domain.id if domain else None,
    )


@pytest.fixture
def pipeline(session_factory: Sessions, tmp_path: Path) -> Pipeline:
    return Pipeline(session_factory, tmp_path)


def test_tls_report_is_routed_parsed_stored_and_deduplicated(pipeline: Pipeline) -> None:
    acme = pipeline.onboard("acme")
    [job] = deliver(pipeline, acme, tls_report())
    result = pipeline.process(job)
    assert result.outcome == JobOutcome.SUCCEEDED and result.reports_created == 1

    with pipeline.sessions() as db:
        report = db.scalars(select(TlsReport)).one()
        assert (report.organization_id, report.domain_id) == (
            acme.domain.organization_id,
            acme.domain.id,
        )
        assert report.reporter_org == "Google Inc."
        assert report.date_begin == datetime(2026, 12, 2, tzinfo=UTC)
        assert (report.successful_sessions, report.failed_sessions) == (5326, 303)
        assert len(report.policies[0]["failure_details"]) == 3

    # The same report in a second email is not stored twice.
    [again] = deliver(pipeline, acme, tls_report())
    assert pipeline.process(again).duplicates == 1
    assert pipeline.count(TlsReport) == 1


def test_summary_sums_sessions_and_groups_failures(pipeline: Pipeline) -> None:
    acme = pipeline.onboard("acme")
    other = pipeline.onboard("other", domain="other.example")
    for report in (tls_report(), tls_report(**{"report-id": "second"})):
        [job] = deliver(pipeline, acme, report)
        pipeline.process(job)

    with pipeline.sessions() as db:
        summary = tls_report_service.summary(db, december(acme))
        assert (summary.reports, summary.successful_sessions, summary.failed_sessions) == (
            2,
            10652,
            606,
        )
        assert [(f.result_type, f.receiving_mx_hostname, f.sessions) for f in summary.failures] == [
            ("starttls-not-supported", "mx2.acme.example", 400),
            ("certificate-expired", "mx1.acme.example", 200),
            ("validation-failure", None, 6),
        ]
        page = tls_report_service.list_reports(db, december(acme, domain=True), page=1, page_size=1)
        assert page.total == 2 and len(page.items) == 1
        assert page.items[0].policy_types == ["sts"]
        assert page.items[0].domain_name == "acme.example"

        # Another tenant sees none of it.
        empty = tls_report_service.summary(db, december(other))
        assert (empty.reports, empty.failed_sessions, empty.failures) == (0, 0, [])


def test_report_naming_a_domain_the_tenant_does_not_own_is_rejected(pipeline: Pipeline) -> None:
    acme = pipeline.onboard("acme")
    report = tls_report()
    foreign = json.loads(json.dumps(report["policies"][0]))
    foreign["policy"]["policy-domain"] = "victim.example"
    report["policies"].append(foreign)  # first policy routes it to acme; the second must not
    [job] = deliver(pipeline, acme, report)

    result = pipeline.process(job)
    assert result.outcome == JobOutcome.FAILED
    assert result.error_code == ParseErrorCode.DOMAIN_MISMATCH
    assert pipeline.count(TlsReport) == 0


def test_tls_report_for_an_unverified_domain_is_unmatched(pipeline: Pipeline) -> None:
    acme = pipeline.onboard("acme")
    report = tls_report()
    report["policies"][0]["policy"]["policy-domain"] = "unknown.example"
    assert deliver(pipeline, acme, report) == []
    with pipeline.sessions() as db:
        ingestion = db.scalars(select(EmailIngestion)).one()
        assert ingestion.status == IngestionStatus.UNMATCHED
        assert ingestion.error_code == "unverified_domain"


def test_invalid_tls_report_fails_with_a_diagnostic(pipeline: Pipeline) -> None:
    acme = pipeline.onboard("acme")
    report = tls_report()
    del report["organization-name"]
    [job] = deliver(pipeline, acme, report)
    result = pipeline.process(job)
    assert result.outcome == JobOutcome.FAILED
    assert result.error_code == ParseErrorCode.INVALID_REPORT
    assert "organization-name" in (pipeline.job(job).last_error or "")


def test_deleting_a_domain_deletes_its_tls_reports(pipeline: Pipeline) -> None:
    acme = pipeline.onboard("acme")
    [job] = deliver(pipeline, acme, tls_report())
    pipeline.process(job)
    with pipeline.sessions() as db:
        ids = {"organization_id": acme.domain.organization_id, "domain_id": acme.domain.id}
        domain_service.disable_domain(db, **ids)
        domain_service.delete_domain(db, **ids)
        db.commit()
    assert pipeline.count(TlsReport) == 0
