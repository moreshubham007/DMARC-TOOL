"""Phase 6 analytics API against PostgreSQL with exactly known seeded data.

Acceptance criteria covered:
- counts are message counts, not record-row counts
- a message passing both SPF and DKIM is not double-counted
- DMARC pass is based on aligned SPF or aligned DKIM (raw pass is reported separately)
- all queries are tenant-scoped
- large result sets are paginated
"""

import secrets
import uuid
from datetime import UTC, date, datetime, timedelta
from ipaddress import ip_address
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.database.models import (
    Attachment,
    AuthResult,
    DmarcRecord,
    DmarcReport,
    EmailIngestion,
    MailboxAccount,
    Organization,
    ProcessingJob,
    ReportingEndpoint,
)
from app.database.models.enums import (
    AttachmentStatus,
    AuthMethod,
    AuthResultValue,
    Disposition,
    DmarcPolicy,
    EndpointStatus,
    IngestionStatus,
    JobStatus,
    JobTaskType,
    PolicyEvalResult,
)
from tests.conftest import ApiHarness

pytestmark = pytest.mark.integration

API = "/api/v1"
DAY = datetime(2026, 3, 10, tzinfo=UTC)
PERIOD = {"start": "2026-03-01", "end": "2026-03-31"}

P, F = PolicyEvalResult.PASS, PolicyEvalResult.FAIL

# (ip, messages, dkim, spf, disposition, auth results [(method, domain, result, aligned)])
MAIN_RECORDS: list[tuple[str, int, PolicyEvalResult, PolicyEvalResult, Disposition, list[Any]]] = [
    # both aligned -> 10 messages, counted ONCE as DMARC pass; two raw DKIM passes
    (
        "192.0.2.1",
        10,
        P,
        P,
        Disposition.NONE,
        [
            ("dkim", "acme.example", "pass", True),
            ("dkim", "esp.example", "pass", False),
            ("spf", "acme.example", "pass", True),
        ],
    ),
    ("192.0.2.2", 5, P, F, Disposition.NONE, [("dkim", "acme.example", "pass", True)]),
    ("192.0.2.3", 3, F, P, Disposition.NONE, [("spf", "mail.acme.example", "pass", True)]),
    # raw SPF pass but NOT aligned -> DMARC fail
    ("203.0.113.9", 7, F, F, Disposition.QUARANTINE, [("spf", "bulk.example", "pass", False)]),
    ("2001:db8::7", 2, F, F, Disposition.REJECT, [("spf", "spoof.example", "fail", False)]),
]
# messages 27 | pass 18 | fail 9 | dkim aligned 15 | spf aligned 13 | both 10
# dkim raw 15 | spf raw 20 | dispositions 18/7/2 | 5 record rows


class Seeder:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self.sessions = sessions
        self._uid = 0

    def org_id(self, slug: str) -> uuid.UUID:
        with self.sessions() as db:
            return db.scalars(select(Organization.id).where(Organization.slug == slug)).one()

    def report(
        self,
        org_id: uuid.UUID,
        domain_id: str,
        records: list[tuple[str, int, PolicyEvalResult, PolicyEvalResult, Disposition, list[Any]]],
        *,
        begin: datetime = DAY,
        reporter: str = "google.com",
        external_id: str | None = None,
    ) -> uuid.UUID:
        self._uid += 1
        with self.sessions() as db:
            mailbox = db.scalars(select(MailboxAccount)).first()
            if mailbox is None:
                mailbox = MailboxAccount(
                    name="central", host="imap.test", username="u", credential_ref="x"
                )
                db.add(mailbox)
                db.flush()
            endpoint = db.scalars(
                select(ReportingEndpoint).where(
                    ReportingEndpoint.organization_id == org_id,
                    ReportingEndpoint.domain_id == uuid.UUID(domain_id),
                    ReportingEndpoint.status == EndpointStatus.ACTIVE,
                )
            ).one()
            ingestion = EmailIngestion(
                mailbox_account_id=mailbox.id,
                organization_id=org_id,
                reporting_endpoint_id=endpoint.id,
                imap_folder="INBOX",
                imap_uidvalidity=1,
                imap_uid=self._uid,
                status=IngestionStatus.EXTRACTED,
                sender="noreply@reporter.example",
            )
            db.add(ingestion)
            db.flush()
            attachment = Attachment(
                organization_id=org_id,
                ingestion_id=ingestion.id,
                filename="r.xml",
                sha256=secrets.token_hex(32),
                size_bytes=100,
                detected_type="xml",
                status=AttachmentStatus.PARSED,
            )
            db.add(attachment)
            db.flush()
            db.add(
                ProcessingJob(
                    organization_id=org_id,
                    ingestion_id=ingestion.id,
                    attachment_id=attachment.id,
                    task_type=JobTaskType.PARSE_ATTACHMENT,
                    status=JobStatus.SUCCEEDED,
                    attempts=1,
                )
            )
            report = DmarcReport(
                organization_id=org_id,
                domain_id=uuid.UUID(domain_id),
                attachment_id=attachment.id,
                external_report_id=external_id or f"r-{self._uid}",
                reporter_org=reporter,
                date_begin=begin,
                date_end=begin + timedelta(seconds=86399),
                policy_domain="acme.example",
                policy_p=DmarcPolicy.NONE,
            )
            db.add(report)
            db.flush()
            for ip, count, dkim, spf, disposition, auth in records:
                record = DmarcRecord(
                    organization_id=org_id,
                    report_id=report.id,
                    source_ip=ip_address(ip),
                    message_count=count,
                    header_from="acme.example",
                    disposition=disposition,
                    eval_dkim=dkim,
                    eval_spf=spf,
                    derived_dmarc_pass=P in (dkim, spf),
                    # As the parser sets them: any raw pass among the auth results.
                    dkim_raw_pass=any(m == "dkim" and r == "pass" for m, _, r, *_ in auth),
                    spf_raw_pass=any(m == "spf" and r == "pass" for m, _, r, *_ in auth),
                )
                db.add(record)
                db.flush()
                for method, domain, result, aligned, *selector in auth:  # optional DKIM selector
                    db.add(
                        AuthResult(
                            organization_id=org_id,
                            record_id=record.id,
                            method=AuthMethod(method),
                            domain=domain,
                            result=AuthResultValue(result),
                            aligned=aligned,
                            selector=selector[0] if selector else None,
                        )
                    )
            db.commit()
            return report.id


@pytest.fixture
def seeded(api: ApiHarness) -> tuple[TestClient, Seeder, str, uuid.UUID]:
    client = api.signup("owner@acme.example", "Acme")
    domain_id = client.post(f"{API}/domains", json={"domain": "acme.example"}).json()["domain"][
        "id"
    ]
    seeder = Seeder(api.sessions)
    org_id = seeder.org_id("acme")
    seeder.report(org_id, domain_id, MAIN_RECORDS)
    return client, seeder, domain_id, org_id


def _get(client: TestClient, path: str, **params: Any) -> Any:
    resp = client.get(f"{API}{path}", params=params)
    assert resp.status_code == 200, resp.text
    return resp.json()


# --- counting rules


def test_raw_pass_flags_are_backfilled_by_the_migration(
    seeded: Any, alembic_config: Config, session_factory: sessionmaker[Session]
) -> None:
    """Records stored before the flags existed get them from their auth_results."""
    client, *_ = seeded
    with session_factory() as db:  # as if stored before the migration: flags unset
        db.execute(update(DmarcRecord).values(dkim_raw_pass=False, spf_raw_pass=False))
        db.commit()
    assert _get(client, "/dashboard/overview", **PERIOD)["summary"]["dkim_raw_pass"] == 0

    command.downgrade(alembic_config, "6bf790421a7c")
    command.upgrade(alembic_config, "head")

    summary = _get(client, "/dashboard/overview", **PERIOD)["summary"]
    assert (summary["dkim_raw_pass"], summary["spf_raw_pass"]) == (15, 20)


def test_overview_counts_messages_alignment_and_dispositions(seeded: Any) -> None:
    client, *_ = seeded
    body = _get(client, "/dashboard/overview", **PERIOD)
    assert body["summary"] == {
        "messages": 27,  # not 5 (record rows)
        "dmarc_pass": 18,  # the 10 "both aligned" messages counted once
        "dmarc_fail": 9,
        "dmarc_pass_rate": round(18 / 27, 4),
        "dkim_aligned_pass": 15,
        "spf_aligned_pass": 13,
        "both_aligned_pass": 10,
        "dkim_raw_pass": 15,  # record with two DKIM passes counted once
        "spf_raw_pass": 20,  # includes 7 unaligned raw passes...
        "disposition_none": 18,
        "disposition_quarantine": 7,
        "disposition_reject": 2,
    }
    assert (
        body["summary"]["spf_raw_pass"] > body["summary"]["spf_aligned_pass"]
    )  # ...not DMARC pass
    assert body["reports"] == 1
    assert body["period"] == {"start": "2026-03-01", "end": "2026-03-31"}
    (domain,) = body["domains"]
    assert (domain["domain_name"], domain["reports_received"], domain["messages"]) == (
        "acme.example",
        True,
        27,
    )
    assert [s["source_ip"] for s in body["top_sources"]][:2] == ["192.0.2.1", "203.0.113.9"]
    assert body["recent_reports"][0]["messages"] == 27


def test_period_and_domain_filters(api: ApiHarness, seeded: Any) -> None:
    client, seeder, domain_id, org_id = seeded
    other = client.post(f"{API}/domains", json={"domain": "other.example"}).json()["domain"]["id"]
    seeder.report(org_id, other, [("198.51.100.1", 100, P, P, Disposition.NONE, [])])
    seeder.report(
        org_id,
        domain_id,
        [("198.51.100.2", 50, F, F, Disposition.NONE, [])],
        begin=datetime(2026, 4, 2, tzinfo=UTC),
    )  # outside March

    assert _get(client, "/dashboard/overview", **PERIOD)["summary"]["messages"] == 127
    scoped = _get(client, "/dashboard/overview", domain_id=domain_id, **PERIOD)
    assert scoped["summary"]["messages"] == 27 and [
        d["domain_name"] for d in scoped["domains"]
    ] == ["acme.example"]
    april = _get(client, "/dashboard/overview", start="2026-04-01", end="2026-04-30")
    assert april["summary"]["messages"] == 50

    assert (
        client.get(
            f"{API}/dashboard/overview", params={"start": "2026-03-10", "end": "2026-03-01"}
        ).status_code
        == 400
    )
    assert (
        client.get(
            f"{API}/dashboard/overview", params={"start": "2024-01-01", "end": "2026-03-01"}
        ).status_code
        == 400
    )


def test_trends_are_zero_filled_daily_and_weekly(seeded: Any) -> None:
    client, seeder, domain_id, org_id = seeded
    seeder.report(
        org_id,
        domain_id,
        [("192.0.2.9", 4, F, F, Disposition.NONE, [])],
        begin=DAY + timedelta(days=2),
        external_id="later",
    )
    daily = _get(client, "/analytics/trends", start="2026-03-09", end="2026-03-13")
    assert [
        (p["date"], p["messages"], p["dmarc_pass"], p["dmarc_fail"]) for p in daily["points"]
    ] == [
        ("2026-03-09", 0, 0, 0),
        ("2026-03-10", 27, 18, 9),
        ("2026-03-11", 0, 0, 0),
        ("2026-03-12", 4, 0, 4),
        ("2026-03-13", 0, 0, 0),
    ]
    weekly = _get(
        client, "/analytics/trends", start="2026-03-01", end="2026-03-15", interval="week"
    )
    assert [(p["date"], p["messages"]) for p in weekly["points"]] == [
        ("2026-02-23", 0),
        ("2026-03-02", 0),
        ("2026-03-09", 31),
    ]


# --- reports


def test_report_list_is_paginated_and_detail_has_records(seeded: Any) -> None:
    client, seeder, domain_id, org_id = seeded
    for n in range(2):
        seeder.report(
            org_id,
            domain_id,
            [("192.0.2.50", 1, P, F, Disposition.NONE, [])],
            begin=DAY - timedelta(days=n + 1),
        )
    first = _get(client, "/reports", page_size=2, **PERIOD)
    second = _get(client, "/reports", page=2, page_size=2, **PERIOD)
    assert (first["total"], len(first["items"]), len(second["items"])) == (3, 2, 1)
    dates = [r["date_begin"] for r in first["items"] + second["items"]]
    assert dates == sorted(dates, reverse=True)
    assert client.get(f"{API}/reports", params={"page_size": 101}).status_code == 422

    report_id = first["items"][0]["id"]
    detail = _get(client, f"/reports/{report_id}", page_size=2)
    assert detail["summary"]["messages"] == 27
    assert detail["records"]["total"] == 5 and len(detail["records"]["items"]) == 2
    top = detail["records"]["items"][0]
    assert (top["source_ip"], top["message_count"], top["dmarc_pass"]) == ("192.0.2.1", 10, True)
    assert len(top["auth_results"]) == 3
    assert detail["policy"]["p"] == "none"


# --- sources


def test_sources_group_by_ip_and_filter_failing(seeded: Any) -> None:
    client, seeder, domain_id, org_id = seeded
    seeder.report(
        org_id, domain_id, [("192.0.2.1", 5, F, F, Disposition.NONE, [])], reporter="Yahoo"
    )
    sources = _get(client, "/sources", **PERIOD)
    top = sources["items"][0]
    assert (
        top["source_ip"],
        top["messages"],
        top["dmarc_pass"],
        top["dmarc_fail"],
        top["reports"],
    ) == (
        "192.0.2.1",
        15,
        10,
        5,
        2,
    )
    failing = _get(client, "/sources", only_failing=True, **PERIOD)
    assert {s["source_ip"] for s in failing["items"]} == {"192.0.2.1", "203.0.113.9", "2001:db8::7"}

    detail = _get(client, "/sources/192.0.2.1", **PERIOD)
    assert detail["summary"]["messages"] == 15
    assert {r["key"]: r["messages"] for r in detail["reporters"]} == {"google.com": 10, "Yahoo": 5}
    assert detail["records"]["total"] == 2
    ipv6 = _get(client, "/sources/2001:db8::7", **PERIOD)
    assert ipv6["summary"]["disposition_reject"] == 2
    assert client.get(f"{API}/sources/not-an-ip").status_code == 400


# --- ingestion logs


def test_ingestion_logs_show_attachments_and_jobs(seeded: Any) -> None:
    client, *_ = seeded
    logs = _get(client, "/ingestion/logs")
    (entry,) = logs["items"]
    assert (entry["status"], entry["domain_name"], entry["sender"]) == (
        "extracted",
        "acme.example",
        "noreply@reporter.example",
    )
    (attachment,) = entry["attachments"]
    assert (attachment["status"], attachment["job_status"], attachment["reports"]) == (
        "parsed",
        "succeeded",
        1,
    )
    assert _get(client, "/ingestion/logs", status="failed")["total"] == 0


# --- isolation and permissions


def test_other_tenant_sees_nothing(api: ApiHarness, seeded: Any) -> None:
    client, _, domain_id, _ = seeded
    report_id = _get(client, "/reports", **PERIOD)["items"][0]["id"]
    other = api.signup("owner@beta.example", "Beta")

    overview = _get(other, "/dashboard/overview", **PERIOD)
    assert overview["summary"]["messages"] == 0 and overview["domains"] == []
    assert _get(other, "/reports", **PERIOD)["total"] == 0
    assert _get(other, "/sources", **PERIOD)["total"] == 0
    assert _get(other, "/sources/192.0.2.1", **PERIOD)["summary"]["messages"] == 0
    assert _get(other, "/ingestion/logs")["total"] == 0
    assert all(p["messages"] == 0 for p in _get(other, "/analytics/trends", **PERIOD)["points"])
    assert other.get(f"{API}/reports/{report_id}").status_code == 404
    assert (
        other.get(f"{API}/dashboard/overview", params={"domain_id": domain_id}).status_code == 404
    )


def test_viewer_can_read_and_anonymous_cannot(api: ApiHarness, seeded: Any) -> None:
    client, *_ = seeded
    client.post(
        f"{API}/organizations/current/invitations",
        json={"email": "vic@acme.example", "role": "viewer"},
    )
    token = api.mailer.token_for("vic@acme.example")
    viewer = api.signup("vic@acme.example", "Vic")
    viewer.post(f"{API}/invitations/accept", json={"token": token})
    assert _get(viewer, "/dashboard/overview", **PERIOD)["summary"]["messages"] == 27
    assert api.client().get(f"{API}/dashboard/overview").status_code == 401


def test_domain_without_reports_is_not_reported_as_receiving(api: ApiHarness) -> None:
    client = api.signup("owner@acme.example", "Acme")
    client.post(f"{API}/domains", json={"domain": "quiet.example"})
    (domain,) = _get(client, "/dashboard/overview")["domains"]
    assert (domain["reports_received"], domain["last_report_at"], domain["messages"]) == (
        False,
        None,
        0,
    )


def test_default_period_is_last_30_days(seeded: Any) -> None:
    client, *_ = seeded
    period = _get(client, "/dashboard/overview")["period"]
    end = date.fromisoformat(period["end"])
    assert end == datetime.now(UTC).date()
    assert (end - date.fromisoformat(period["start"])).days == 29


# --- permanent domain deletion (needs real report data, hence here)


def test_delete_domain_removes_its_data_only(api: ApiHarness, seeded: Any) -> None:
    client, seeder, domain_id, org_id = seeded
    other = client.post(f"{API}/domains", json={"domain": "other.example"}).json()["domain"]["id"]
    seeder.report(org_id, other, MAIN_RECORDS[:1], reporter="yahoo.com")

    path = f"{API}/domains/{domain_id}/permanent"
    assert client.delete(path).status_code == 409  # must be disabled first
    client.delete(f"{API}/domains/{domain_id}")
    assert client.delete(path).status_code == 204
    assert client.get(f"{API}/domains/{domain_id}").status_code == 404

    with api.sessions() as db:
        for model in (DmarcReport, DmarcRecord, EmailIngestion, Attachment, ProcessingJob):
            assert len(db.scalars(select(model)).all()) == 1, model  # only other.example's
    body = _get(client, "/dashboard/overview", **PERIOD)
    assert [d["domain_name"] for d in body["domains"]] == ["other.example"]

    # The name can be added again from scratch.
    assert client.post(f"{API}/domains", json={"domain": "acme.example"}).status_code == 201
