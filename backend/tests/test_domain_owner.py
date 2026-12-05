"""Ownership resolution for the shared reporting address.

The address no longer identifies the tenant, so these are the checks that stop a
report landing in the wrong organization's data.
"""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models import Domain, Organization
from app.database.models.enums import DomainStatus
from app.ingestion.domain_owner import candidate_names, resolve_owner
from app.parser.policy_domain import policy_domain_of
from app.services import domain_service as svc
from tests.helpers import make_settings, verify_domain

pytestmark = pytest.mark.integration

SETTINGS = make_settings()


def _verified(db: Session, slug: str, domain: str) -> Organization:
    org = Organization(name=slug, slug=slug)
    db.add(org)
    db.flush()
    created = svc.add_domain(db, organization_id=org.id, raw_domain=domain, settings=SETTINGS)
    verify_domain(
        db,
        organization_id=org.id,
        domain_id=created.domain.id,
        domain_name=created.domain.domain_name,
        reporting_address=created.reporting_address,
        settings=SETTINGS,
    )
    db.flush()
    return org


def test_candidate_names_walks_parents_but_never_the_tld() -> None:
    assert candidate_names("mail.acme.example") == ["mail.acme.example", "acme.example"]
    assert candidate_names("acme.example") == ["acme.example"]
    assert candidate_names("ACME.Example.") == ["acme.example"]  # normalized


def test_verified_domain_resolves_to_its_organization(db: Session) -> None:
    org = _verified(db, "acme", "acme.example")
    owner = resolve_owner(db, "acme.example")
    assert owner is not None
    assert owner.organization_id == org.id
    assert owner.domain_name == "acme.example"
    assert owner.endpoint_id is not None  # required by tenant_matches_endpoint


def test_unverified_domain_does_not_resolve(db: Session) -> None:
    org = Organization(name="acme", slug="acme")
    db.add(org)
    db.flush()
    svc.add_domain(db, organization_id=org.id, raw_domain="acme.example", settings=SETTINGS)
    db.flush()

    assert resolve_owner(db, "acme.example") is None  # still PENDING


def test_subdomain_resolves_to_the_registered_parent(db: Session) -> None:
    org = _verified(db, "acme", "acme.example")
    owner = resolve_owner(db, "mail.acme.example")
    assert owner is not None and owner.organization_id == org.id


def test_two_verified_claimants_resolve_to_nobody(db: Session) -> None:
    """No tie-break exists once the address is shared, so the report is refused."""
    _verified(db, "tenant-a", "acme.example")
    _verified(db, "tenant-b", "acme.example")

    assert resolve_owner(db, "acme.example") is None


def test_disabled_domain_stops_resolving(db: Session) -> None:
    org = _verified(db, "acme", "acme.example")
    domain = db.scalars(select(Domain).where(Domain.organization_id == org.id)).one()
    domain.status = DomainStatus.DISABLED
    db.flush()

    assert resolve_owner(db, "acme.example") is None


def test_unknown_and_empty_domains_resolve_to_nobody(db: Session) -> None:
    _verified(db, "acme", "acme.example")
    assert resolve_owner(db, "victim.example") is None
    assert resolve_owner(db, "") is None


@pytest.mark.parametrize(
    ("xml", "expected"),
    [
        (
            b"<feedback><policy_published><domain>ACME.com.</domain></policy_published></feedback>",
            "acme.com",
        ),
        # RFC 9990 reports declare a namespace; the plain path would miss the element.
        (
            b'<feedback xmlns="urn:ietf:params:xml:ns:dmarc-2.0">'
            b"<policy_published><domain>acme.com</domain></policy_published></feedback>",
            "acme.com",
        ),
        (b"<feedback><policy_published></policy_published></feedback>", None),
        (b"not xml at all", None),
    ],
)
def test_policy_domain_is_read_from_both_schemas(xml: bytes, expected: str | None) -> None:
    assert policy_domain_of(xml) == expected


def test_policy_domain_does_not_parse_the_whole_report() -> None:
    """Cost must not grow with record count: a tenant lookup happens on every email.

    The element is read from the head of the document, so a report padded with far
    more records than the scan window still resolves, and does so cheaply.
    """
    head = b"<feedback><policy_published><domain>acme.example</domain></policy_published>"
    padded = head + b"<record><row><source_ip>192.0.2.1</source_ip></row></record>" * 20000
    # Deliberately unterminated: parsing stops at the domain, so it never sees the end.
    assert policy_domain_of(padded) == "acme.example"


def test_a_domain_elsewhere_in_the_report_is_not_mistaken_for_the_policy_domain() -> None:
    """Only policy_published/domain decides the tenant.

    Records carry their own <domain> under <identifiers>. Accepting one of those
    would let a sender name any tenant simply by adding a record.
    """
    xml = (
        b"<feedback>"
        b"<record><identifiers><domain>victim.example</domain></identifiers></record>"
        b"<policy_published><domain>acme.example</domain></policy_published>"
        b"</feedback>"
    )
    assert policy_domain_of(xml) == "acme.example"
