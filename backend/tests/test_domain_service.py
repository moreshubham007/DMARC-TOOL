"""Phase 3 service layer against PostgreSQL (rolled back per test)."""

import re

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database.models import AuditLog, DnsCheck, Organization, ReportingEndpoint
from app.database.models.enums import DmarcPolicy, DnsCheckStatus, DomainStatus, EndpointStatus
from app.services import domain_service as svc
from app.services.dns.instructions import Publisher
from app.services.dns.resolver import LookupStatus, TxtLookup
from app.services.errors import ConflictError, NotFoundError, ValidationError
from tests.helpers import FakeResolver, make_settings

pytestmark = pytest.mark.integration

SETTINGS = make_settings()
REPORTING = SETTINGS.reporting_domain


def _org(db: Session, slug: str) -> Organization:
    org = Organization(name=slug, slug=slug)
    db.add(org)
    db.flush()
    return org


def _published(resolver: FakeResolver, domain: str, dmarc: str, authorized: bool = True) -> None:
    resolver.set(f"_dmarc.{domain}", dmarc)
    if authorized:
        resolver.set(f"{domain}._report._dmarc.{REPORTING}", "v=DMARC1")


def test_add_domain_normalizes_and_creates_hashed_endpoint(db: Session) -> None:
    org = _org(db, "acme")
    created = svc.add_domain(
        db, organization_id=org.id, raw_domain=" Example.COM. ", settings=SETTINGS
    )

    assert created.domain.domain_name == "example.com"
    assert created.domain.organization_id == org.id
    assert created.domain.status == DomainStatus.PENDING
    assert created.reporting_address == f"reports@{REPORTING}"  # shared by every customer
    # The endpoint still carries a hashed token: addresses issued before the shared
    # address are published in customer DNS and must keep reaching the mailbox.
    assert re.fullmatch(r"[0-9a-f]{64}", created.endpoint.recipient_token_hash)
    assert db.scalar(select(func.count()).select_from(AuditLog)) == 1


def test_add_domain_rejects_duplicates_and_invalid_names(db: Session) -> None:
    org_a, org_b = _org(db, "a"), _org(db, "b")
    svc.add_domain(db, organization_id=org_a.id, raw_domain="example.com", settings=SETTINGS)
    with pytest.raises(ConflictError):
        svc.add_domain(db, organization_id=org_a.id, raw_domain="EXAMPLE.com", settings=SETTINGS)
    # Another organization may add the same domain.
    svc.add_domain(db, organization_id=org_b.id, raw_domain="example.com", settings=SETTINGS)
    with pytest.raises(ValidationError):
        svc.add_domain(db, organization_id=org_a.id, raw_domain="not a domain", settings=SETTINGS)


def test_rotation_revokes_previous_address(db: Session) -> None:
    org = _org(db, "acme")
    first = svc.add_domain(db, organization_id=org.id, raw_domain="a.example", settings=SETTINGS)
    second = svc.rotate_reporting_endpoint(
        db, organization_id=org.id, domain_id=first.domain.id, settings=SETTINGS
    )
    # The shared address does not change; rotation revokes the endpoint behind it.
    assert second.reporting_address == first.reporting_address
    db.refresh(first.endpoint)
    assert first.endpoint.status == EndpointStatus.REVOKED and first.endpoint.revoked_at
    active = db.scalars(
        select(ReportingEndpoint).where(ReportingEndpoint.status == EndpointStatus.ACTIVE)
    ).all()
    assert [e.id for e in active] == [second.endpoint.id]


def test_other_tenant_cannot_access_domain(db: Session) -> None:
    org_a, org_b = _org(db, "a"), _org(db, "b")
    domain = svc.add_domain(
        db, organization_id=org_a.id, raw_domain="a.example", settings=SETTINGS
    ).domain
    resolver = FakeResolver()

    with pytest.raises(NotFoundError):
        svc.get_domain(db, org_b.id, domain.id)
    with pytest.raises(NotFoundError):
        svc.rotate_reporting_endpoint(
            db, organization_id=org_b.id, domain_id=domain.id, settings=SETTINGS
        )
    with pytest.raises(NotFoundError):
        svc.run_dns_check(
            db, organization_id=org_b.id, domain_id=domain.id, resolver=resolver, settings=SETTINGS
        )
    with pytest.raises(NotFoundError):
        svc.get_reporting_setup(
            db, organization_id=org_b.id, domain_id=domain.id, settings=SETTINGS
        )
    with pytest.raises(NotFoundError):
        svc.list_dns_checks(db, org_b.id, domain.id)
    assert resolver.queried == []  # no DNS work done for the wrong tenant
    assert svc.list_domains(db, org_b.id) == []


def test_dns_check_verifies_domain_when_fully_configured(db: Session) -> None:
    org = _org(db, "acme")
    created = svc.add_domain(db, organization_id=org.id, raw_domain="a.example", settings=SETTINGS)
    resolver = FakeResolver()
    _published(
        resolver,
        "a.example",
        f"v=DMARC1; p=reject; sp=none; pct=50; rua=mailto:{created.reporting_address}",
    )

    summary = svc.run_dns_check(
        db,
        organization_id=org.id,
        domain_id=created.domain.id,
        resolver=resolver,
        settings=SETTINGS,
    )

    assert summary.verified and summary.address_published
    domain = created.domain
    assert domain.status == DomainStatus.ACTIVE
    assert (domain.dmarc_policy, domain.subdomain_policy, domain.pct) == (
        DmarcPolicy.REJECT,
        DmarcPolicy.NONE,
        50,
    )
    assert domain.dns_checked_at is not None
    assert db.scalar(select(func.count()).select_from(DnsCheck)) == 3  # DMARC, auth, SPF

    setup = svc.get_reporting_setup(
        db, organization_id=org.id, domain_id=domain.id, settings=SETTINGS
    )
    assert setup.verified and setup.dns_record_detected
    assert not setup.reports_received  # DNS detected != reports received
    assert setup.authorization_instruction.publisher == Publisher.PLATFORM


def test_dns_check_preserves_existing_policy_in_suggestion(db: Session) -> None:
    org = _org(db, "acme")
    created = svc.add_domain(db, organization_id=org.id, raw_domain="a.example", settings=SETTINGS)
    resolver = FakeResolver()
    _published(resolver, "a.example", "v=DMARC1; p=reject; rua=mailto:sec@a.example")

    summary = svc.run_dns_check(
        db,
        organization_id=org.id,
        domain_id=created.domain.id,
        resolver=resolver,
        settings=SETTINGS,
    )
    assert not summary.verified
    assert created.domain.status == DomainStatus.PENDING
    assert created.domain.dmarc_policy == DmarcPolicy.REJECT

    setup = svc.get_reporting_setup(
        db, organization_id=org.id, domain_id=created.domain.id, settings=SETTINGS
    )
    assert setup.dmarc_instruction.value == (
        f"v=DMARC1; p=reject; rua=mailto:sec@a.example,mailto:{created.reporting_address}"
    )
    assert not setup.dns_record_detected


def test_transient_dns_failure_keeps_previous_state(db: Session) -> None:
    org = _org(db, "acme")
    created = svc.add_domain(db, organization_id=org.id, raw_domain="a.example", settings=SETTINGS)
    resolver = FakeResolver()
    _published(
        resolver, "a.example", f"v=DMARC1; p=quarantine; rua=mailto:{created.reporting_address}"
    )
    svc.run_dns_check(
        db,
        organization_id=org.id,
        domain_id=created.domain.id,
        resolver=resolver,
        settings=SETTINGS,
    )
    assert created.domain.status == DomainStatus.ACTIVE

    resolver.answers["_dmarc.a.example"] = TxtLookup(LookupStatus.TIMEOUT)
    summary = svc.run_dns_check(
        db,
        organization_id=org.id,
        domain_id=created.domain.id,
        resolver=resolver,
        settings=SETTINGS,
    )
    assert summary.dmarc.status == DnsCheckStatus.TIMEOUT
    assert created.domain.status == DomainStatus.ACTIVE  # not downgraded by a timeout
    assert created.domain.dmarc_policy == DmarcPolicy.QUARANTINE


def test_removed_record_returns_domain_to_pending(db: Session) -> None:
    org = _org(db, "acme")
    created = svc.add_domain(db, organization_id=org.id, raw_domain="a.example", settings=SETTINGS)
    resolver = FakeResolver()
    _published(resolver, "a.example", f"v=DMARC1; p=none; rua=mailto:{created.reporting_address}")
    svc.run_dns_check(
        db,
        organization_id=org.id,
        domain_id=created.domain.id,
        resolver=resolver,
        settings=SETTINGS,
    )

    del resolver.answers["_dmarc.a.example"]
    svc.run_dns_check(
        db,
        organization_id=org.id,
        domain_id=created.domain.id,
        resolver=resolver,
        settings=SETTINGS,
    )
    assert created.domain.status == DomainStatus.PENDING
    assert created.domain.dmarc_policy is None


def test_rotation_requires_reverification(db: Session) -> None:
    org = _org(db, "acme")
    created = svc.add_domain(db, organization_id=org.id, raw_domain="a.example", settings=SETTINGS)
    resolver = FakeResolver()
    _published(resolver, "a.example", f"v=DMARC1; p=none; rua=mailto:{created.reporting_address}")
    svc.run_dns_check(
        db,
        organization_id=org.id,
        domain_id=created.domain.id,
        resolver=resolver,
        settings=SETTINGS,
    )
    assert created.domain.status == DomainStatus.ACTIVE

    svc.rotate_reporting_endpoint(
        db, organization_id=org.id, domain_id=created.domain.id, settings=SETTINGS
    )
    assert created.domain.status == DomainStatus.PENDING
    summary = svc.run_dns_check(
        db,
        organization_id=org.id,
        domain_id=created.domain.id,
        resolver=resolver,
        settings=SETTINGS,
    )
    # The address is shared and unchanged, so it is still published; what rotation
    # does is revoke the endpoint and clear ACTIVE until the next check confirms it.
    assert summary.address_published and summary.verified
    assert created.domain.status == DomainStatus.ACTIVE


def test_setup_before_first_check(db: Session) -> None:
    org = _org(db, "acme")
    created = svc.add_domain(db, organization_id=org.id, raw_domain="a.example", settings=SETTINGS)
    setup = svc.get_reporting_setup(
        db, organization_id=org.id, domain_id=created.domain.id, settings=SETTINGS
    )
    assert setup.reporting_address == created.reporting_address
    assert setup.dmarc_status is None and setup.dmarc_instruction.name == "_dmarc.a.example"
    assert setup.authorization_instruction.name == f"a.example._report._dmarc.{REPORTING}"
