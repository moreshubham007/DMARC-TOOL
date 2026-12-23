"""Sender names, SPF/DKIM health and the guided path to p=reject, against PostgreSQL."""

import base64
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models import DmarcRecord, DnsCheck, SenderName
from app.database.models.enums import Disposition, DnsCheckType, PolicyEvalResult
from app.services import sender_names
from app.services.report_processing import JobOutcome
from tests.conftest import ApiHarness
from tests.helpers import FakeResolver
from tests.test_analytics_api import Seeder
from tests.test_report_processing import Pipeline, Sessions, fixture

pytestmark = pytest.mark.integration

API = "/api/v1"
P, F = PolicyEvalResult.PASS, PolicyEvalResult.FAIL
NOON = datetime.now(UTC).replace(hour=12, minute=0, second=0, microsecond=0)


def _days_ago(n: int) -> datetime:
    return NOON - timedelta(days=n)


@pytest.fixture
def acme(api: ApiHarness) -> tuple[TestClient, Seeder, str, Any]:
    client = api.signup("owner@acme.example", "Acme")
    domain_id = client.post(f"{API}/domains", json={"domain": "acme.example"}).json()["domain"][
        "id"
    ]
    seeder = Seeder(api.sessions)
    return client, seeder, domain_id, seeder.org_id("acme")


def _publish(api: ApiHarness, client: TestClient, domain_id: str, dmarc: str) -> None:
    api.resolver.set("_dmarc.acme.example", dmarc)
    assert client.post(f"{API}/domains/{domain_id}/dns-check").status_code == 200


def _name(api: ApiHarness, ip: str, name: str) -> None:
    with api.sessions() as db:
        db.add(SenderName(ip=ip_address(ip), name=name, looked_up_at=NOON))
        db.commit()


# --------------------------------------------------------------------------- sender names


def test_processed_reports_queue_their_ips_for_naming(
    session_factory: Sessions, tmp_path: Path
) -> None:
    pipeline = Pipeline(session_factory, tmp_path)
    acme = pipeline.onboard("acme")
    [job] = pipeline.deliver(acme, "google.xml", "text/xml", fixture("google"))
    assert pipeline.process(job).outcome == JobOutcome.SUCCEEDED

    with session_factory() as db:
        ips = set(db.scalars(select(DmarcRecord.source_ip)))
        queued = db.scalars(select(SenderName)).all()
        assert ips and {row.ip for row in queued} == ips
        assert all(row.looked_up_at is None for row in queued)


def test_naming_runs_once_per_ip_and_refreshes_after_30_days(db: Session) -> None:
    now = datetime(2026, 12, 1, tzinfo=UTC)
    db.add_all([SenderName(ip=ip_address("198.51.100.7")), SenderName(ip=ip_address("192.0.2.1"))])
    db.flush()
    resolver = FakeResolver(ptr={"198.51.100.7": "o1.ptr123.sendgrid.net"})
    resolver.addresses["o1.ptr123.sendgrid.net"] = {"198.51.100.7"}

    assert sender_names.name_pending(db, resolver, now=now) == 2
    named = {str(s.ip): (s.name, s.category) for s in db.scalars(select(SenderName))}
    assert named == {"198.51.100.7": ("Twilio SendGrid", "Marketing"), "192.0.2.1": (None, None)}
    assert sender_names.name_pending(db, resolver, now=now + timedelta(days=1)) == 0
    assert sender_names.name_pending(db, resolver, now=now + timedelta(days=31)) == 2


def test_sources_show_who_sends(api: ApiHarness, acme: Any) -> None:
    client, seeder, domain_id, org_id = acme
    seeder.report(org_id, domain_id, [("198.51.100.7", 4, P, P, Disposition.NONE, [])])
    seeder.report(org_id, domain_id, [("192.0.2.9", 1, F, F, Disposition.NONE, [])])
    _name(api, "198.51.100.7", "Twilio SendGrid")
    period = {"start": "2026-03-01", "end": "2026-03-31"}  # the seeder's default day

    items = client.get(f"{API}/sources", params=period).json()["items"]
    assert [(i["source_ip"], i["sender"]["name"]) for i in items] == [
        ("198.51.100.7", "Twilio SendGrid"),
        ("192.0.2.9", None),  # not looked up yet
    ]
    detail = client.get(f"{API}/sources/198.51.100.7", params=period).json()
    assert detail["sender"]["name"] == "Twilio SendGrid"


# --------------------------------------------------------------------------- SPF and DKIM


def _dkim_key() -> str:
    weak = 1024  # deliberately weak: the check must flag it
    key = rsa.generate_private_key(public_exponent=65537, key_size=weak).public_key()
    return base64.b64encode(
        key.public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    ).decode()


def test_dns_check_reports_spf_and_dkim_for_selectors_seen(api: ApiHarness, acme: Any) -> None:
    client, seeder, domain_id, org_id = acme
    dkim = [
        ("dkim", "acme.example", "pass", True, "s1"),
        ("dkim", "mail.acme.example", "fail", True, "gone"),
        ("dkim", "sendgrid.net", "pass", False, "s1"),  # the ESP's own key: not ours to check
        ("dkim", "acme.example", "pass", True, "bad selector!"),  # never put into DNS
    ]
    seeder.report(org_id, domain_id, [("192.0.2.1", 5, P, P, Disposition.NONE, dkim)], begin=NOON)
    api.resolver.set("acme.example", "v=spf1 include:_spf.esp.example ?all")
    api.resolver.set("_spf.esp.example", "v=spf1 ip4:192.0.2.0/24 ~all")
    api.resolver.set("s1._domainkey.acme.example", f"v=DKIM1; k=rsa; p={_dkim_key()}")

    assert client.post(f"{API}/domains/{domain_id}/dns-check").status_code == 200
    health = client.get(f"{API}/domains/{domain_id}/email-health").json()

    assert health["spf"]["status"] == "valid"
    assert health["spf"]["detail"] == "Uses 1 of 10 DNS lookups."
    assert [f["level"] for f in health["spf"]["findings"]] == ["warning"]  # ?all
    assert [(d["queried_name"], d["status"], d["detail"]) for d in health["dkim"]] == [
        ("gone._domainkey.mail.acme.example", "missing", "No DKIM key."),
        ("s1._domainkey.acme.example", "valid", "RSA 1024-bit key"),
    ]
    assert [f["level"] for f in health["dkim"][1]["findings"]] == ["warning"]  # rotate to 2048
    assert "sendgrid.net" not in str(api.resolver.queried)
    with api.sessions() as db:  # the history keeps every check type
        types = set(db.scalars(select(DnsCheck.check_type)))
    assert types == {
        DnsCheckType.DMARC,
        DnsCheckType.REPORT_AUTHORIZATION,
        DnsCheckType.SPF,
        DnsCheckType.DKIM,
    }


def test_email_health_before_any_check(acme: Any) -> None:
    client, _, domain_id, _ = acme
    # Adding a domain runs one DNS check; SPF is missing in the fake DNS.
    health = client.get(f"{API}/domains/{domain_id}/email-health").json()
    assert health["spf"]["status"] == "missing" and health["dkim"] == []


# --------------------------------------------------------------------------- policy guide


def _guide(client: TestClient, domain_id: str) -> Any:
    resp = client.get(f"{API}/domains/{domain_id}/policy-guide")
    assert resp.status_code == 200, resp.text
    return resp.json()


def _daily(seeder: Seeder, org_id: Any, domain_id: str, days: int, records: list[Any]) -> None:
    for n in range(days):
        seeder.report(org_id, domain_id, records, begin=_days_ago(n))


def test_guide_starts_with_setup_then_collects_two_weeks(api: ApiHarness, acme: Any) -> None:
    client, seeder, domain_id, org_id = acme
    assert _guide(client, domain_id)["step"] == "setup"

    _publish(api, client, domain_id, "v=DMARC1; p=none; rua=mailto:dmarc@acme.example")
    _daily(seeder, org_id, domain_id, 3, [("192.0.2.1", 10, P, P, Disposition.NONE, [])])
    guide = _guide(client, domain_id)
    assert (guide["step"], guide["ready"], guide["days_with_data"]) == ("monitor", False, 3)
    assert "3 of 14 days" in guide["message"] and guide["next_record"] is None


def test_guide_names_own_senders_that_fail(api: ApiHarness, acme: Any) -> None:
    client, seeder, domain_id, org_id = acme
    _publish(api, client, domain_id, "v=DMARC1; p=none; rua=mailto:dmarc@acme.example")
    _daily(
        seeder,
        org_id,
        domain_id,
        14,
        [
            ("192.0.2.1", 90, P, P, Disposition.NONE, []),
            ("198.51.100.7", 6, P, F, Disposition.NONE, []),  # Mailchimp: mostly passes...
            ("198.51.100.8", 4, F, F, Disposition.NONE, []),  # ...but this IP of it fails
            ("203.0.113.66", 50, F, F, Disposition.NONE, []),  # never passes: spoofing
        ],
    )
    _name(api, "198.51.100.7", "Intuit Mailchimp")
    _name(api, "198.51.100.8", "Intuit Mailchimp")

    guide = _guide(client, domain_id)
    assert not guide["ready"] and "Only 96.0%" in guide["message"]
    assert guide["to_fix"] == [{"name": "Intuit Mailchimp", "messages": 140, "passed": 84}]
    assert guide["other_failing"] == 700  # 203.0.113.66, 14 days x 50


def test_guide_suggests_the_next_record_when_ready(api: ApiHarness, acme: Any) -> None:
    client, seeder, domain_id, org_id = acme
    _publish(
        api, client, domain_id, "v=DMARC1; p=none; pct=50; rua=mailto:dmarc@acme.example; fo=1"
    )
    _daily(
        seeder,
        org_id,
        domain_id,
        14,
        [
            ("192.0.2.1", 100, P, P, Disposition.NONE, []),
            ("203.0.113.66", 7, F, F, Disposition.NONE, []),
        ],
    )

    guide = _guide(client, domain_id)
    assert guide["ready"] and guide["next_step"] == "p=quarantine"
    # Only p changes; pct is dropped (100%); the customer's other tags are kept.
    assert guide["next_record"] == "v=DMARC1; p=quarantine; rua=mailto:dmarc@acme.example; fo=1"
    assert "98 failing messages came from senders that never pass" in guide["message"]


def test_guide_waits_two_weeks_after_a_policy_change(api: ApiHarness, acme: Any) -> None:
    client, seeder, domain_id, org_id = acme
    _daily(seeder, org_id, domain_id, 14, [("192.0.2.1", 10, P, P, Disposition.NONE, [])])
    _publish(api, client, domain_id, "v=DMARC1; p=quarantine; rua=mailto:dmarc@acme.example")

    guide = _guide(client, domain_id)
    assert (guide["step"], guide["ready"], guide["next_step"]) == ("quarantine", False, "p=reject")
    assert "Wait until" in guide["message"]

    with api.sessions() as db:  # pretend the switch happened 15 days ago
        for check in db.scalars(select(DnsCheck).where(DnsCheck.check_type == DnsCheckType.DMARC)):
            check.checked_at = _days_ago(15 if check.value else 16)  # the missing one was first
        db.commit()
    guide = _guide(client, domain_id)
    assert guide["ready"]
    assert guide["next_record"] == "v=DMARC1; p=reject; rua=mailto:dmarc@acme.example"


def test_guide_finishes_with_subdomains(api: ApiHarness, acme: Any) -> None:
    client, _, domain_id, _ = acme
    _publish(api, client, domain_id, "v=DMARC1; p=reject; sp=none; rua=mailto:d@acme.example")
    assert _guide(client, domain_id)["next_step"] == "sp=reject"

    _publish(api, client, domain_id, "v=DMARC1; p=reject; rua=mailto:d@acme.example")
    guide = _guide(client, domain_id)
    assert (guide["step"], guide["next_step"]) == ("protected", None)


def test_guide_and_health_are_tenant_scoped(api: ApiHarness, acme: Any) -> None:
    _, _, domain_id, _ = acme
    other = api.signup("owner@beta.example", "Beta")
    for path in ("policy-guide", "email-health"):
        assert other.get(f"{API}/domains/{domain_id}/{path}").status_code == 404
