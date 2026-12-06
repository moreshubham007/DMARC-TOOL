"""Structured logs, request IDs and Prometheus metrics (Phase 8)."""

import json
import logging
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import REDACTED, JsonFormatter
from app.database.models import ProcessingJob
from app.database.models.enums import JobStatus, JobTaskType
from app.services import metrics_service

from .conftest import ApiHarness
from .test_schema_constraints import (
    make_domain,
    make_endpoint,
    make_ingestion,
    make_mailbox,
    make_org,
)


def _value(body: str, series: str) -> float:
    """The sample value of one series in a Prometheus text response."""
    return next(
        float(line.split()[-1]) for line in body.splitlines() if line.startswith(series + " ")
    )


def _record(message: str, **extra: object) -> logging.LogRecord:
    record = logging.makeLogRecord({"name": "test", "levelname": "INFO", "msg": message})
    record.__dict__.update(extra)
    return record


def test_json_log_lines_carry_fields_and_redact_secrets() -> None:
    line = JsonFormatter().format(
        _record(
            "Login failed",
            request_id="abc123",
            password="hunter2",  # noqa: S106 - checking it is removed
            details={"csrf_token": "t0k3n", "email_domain": "example.com"},
        )
    )
    entry = json.loads(line)
    assert entry["message"] == "Login failed"
    assert entry["level"] == "info"
    assert entry["request_id"] == "abc123"
    assert entry["password"] == REDACTED
    assert entry["details"] == {"csrf_token": REDACTED, "email_domain": "example.com"}
    assert "hunter2" not in line and "t0k3n" not in line


def test_every_response_has_a_request_id(api: ApiHarness) -> None:
    client = api.client()
    generated = client.get("/api/v1/health").headers["X-Request-ID"]
    assert len(generated) == 32
    # Nginx's ID is kept; anything that doesn't look like an ID is replaced.
    assert (
        client.get("/api/v1/health", headers={"X-Request-ID": "nginx-42"}).headers["X-Request-ID"]
        == "nginx-42"
    )
    bad = client.get("/api/v1/health", headers={"X-Request-ID": "x\ny" * 40})
    assert bad.headers["X-Request-ID"] != "x\ny" * 40


def test_requests_are_logged_once_without_query_strings(
    api: ApiHarness, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="app.request"):
        api.client().get("/api/v1/auth/me?token=secret-value")
    lines = [r for r in caplog.records if r.name == "app.request"]
    assert len(lines) == 1
    assert lines[0].__dict__["status"] == 401
    assert lines[0].__dict__["route"] == "/api/v1/auth/me"
    # (The test HTTP client logs full URLs itself; only the API's own line matters here.)
    assert all("secret-value" not in JsonFormatter().format(r) for r in lines)


def test_metrics_report_pipeline_state(
    api: ApiHarness,
    session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(metrics_service, "get_sessionmaker", lambda: session_factory)
    polled = datetime.now(UTC) - timedelta(minutes=3)
    with session_factory() as db:
        org = make_org(db, "acme")
        endpoint = make_endpoint(db, org.id, make_domain(db, org).id)
        mailbox = make_mailbox(db)
        mailbox.last_polled_at = mailbox.last_successful_poll_at = polled
        ingestion = make_ingestion(db, mailbox, endpoint)
        db.add(
            ProcessingJob(
                organization_id=org.id,
                ingestion_id=ingestion.id,
                task_type=JobTaskType.EXTRACT_ATTACHMENTS,
                status=JobStatus.QUEUED,
                created_at=datetime.now(UTC) - timedelta(minutes=10),
            )
        )
        db.commit()
        mailbox_name = mailbox.name

    client = api.client()
    client.get("/api/v1/health")
    body = client.get("/api/v1/metrics").text

    assert 'dmarc_dependency_up{dependency="database"} 1.0' in body
    last_ok = _value(
        body, f'dmarc_mailbox_last_successful_poll_timestamp_seconds{{mailbox="{mailbox_name}"}}'
    )
    assert abs(last_ok - polled.timestamp()) < 1
    assert 'dmarc_email_ingestions{status="received"} 1.0' in body
    assert 'dmarc_processing_jobs{status="queued",task_type="extract_attachments"} 1.0' in body
    assert 590 < _value(body, "dmarc_processing_job_oldest_queued_age_seconds") < 700
    assert 'dmarc_http_requests_total{method="GET",route="/api/v1/health",status="200"}' in body


def test_metrics_say_when_the_database_is_down(
    api: ApiHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken() -> sessionmaker[Session]:
        raise ConnectionError("db unreachable")

    monkeypatch.setattr(metrics_service, "get_sessionmaker", broken)
    body = api.client().get("/api/v1/metrics").text
    assert 'dmarc_dependency_up{dependency="database"} 0.0' in body
    assert "dmarc_email_ingestions" not in body
    assert "db unreachable" not in body


def test_database_outage_answers_503_without_a_traceback(
    api: ApiHarness, caplog: pytest.LogCaptureFixture
) -> None:
    from sqlalchemy.exc import OperationalError

    from app.database.session import get_db

    def unreachable() -> None:
        raise OperationalError("SELECT 1", {}, ConnectionRefusedError("postgresql://u:pw@db"))

    client = api.signup("owner@acme.example", "Acme")
    api.app.dependency_overrides[get_db] = unreachable
    with caplog.at_level(logging.WARNING):
        resp = client.get("/api/v1/domains")
    assert resp.status_code == 503
    assert resp.headers["Retry-After"] == "5"
    assert "temporarily unavailable" in resp.json()["detail"]
    assert "pw@db" not in caplog.text and "Traceback" not in caplog.text
