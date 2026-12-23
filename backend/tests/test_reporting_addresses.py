"""A platform admin changes the shared reporting address.

Setup pages switch to the new address at once, while every earlier address keeps
verifying domains and getting reports accepted until customers update their DNS.
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.database.models import AuditLog, EmailIngestion, Organization, User
from app.database.models.enums import DomainStatus, IngestionStatus
from app.services import domain_service, reporting_addresses
from app.services.errors import ValidationError
from tests.conftest import ApiHarness
from tests.helpers import FakeResolver, build_email, make_settings
from tests.test_collector import Harness
from tests.test_platform_admin_api import _promote

pytestmark = pytest.mark.integration

SETTINGS = make_settings()
OLD = f"reports@{SETTINGS.reporting_domain}"
NEW = "dmarc@new-reports.example"
API = "/api/v1"


def _admin(db: Session) -> User:
    user = User(email="root@platform.example", password_hash="argon2id$placeholder")
    db.add(user)
    db.flush()
    return user


def test_defaults_to_the_environment_until_an_admin_sets_one(db: Session) -> None:
    admin = _admin(db)
    assert reporting_addresses.accepted(db, SETTINGS) == [OLD]

    assert (
        reporting_addresses.set_current(
            db, " DMARC@New-Reports.Example ", actor=admin, settings=SETTINGS
        )
        == NEW
    )
    assert reporting_addresses.accepted(db, SETTINGS) == [NEW, OLD]
    audit = db.scalars(select(AuditLog)).one()
    assert (audit.action, audit.details) == (
        "platform.reporting_address_changed",
        {"from": OLD, "to": NEW},
    )

    # Going back reuses the earlier row instead of adding one.
    reporting_addresses.set_current(db, OLD, actor=admin, settings=SETTINGS)
    assert reporting_addresses.accepted(db, SETTINGS) == [OLD, NEW]


@pytest.mark.parametrize(
    "raw", ["", "reports", "re+ports@a.example", "reports@localhost", "-x@a.example", "a@b@c"]
)
def test_rejects_addresses_customers_could_not_use(db: Session, raw: str) -> None:
    with pytest.raises(ValidationError):
        reporting_addresses.set_current(db, raw, actor=_admin(db))


def test_domains_on_the_old_address_stay_verified_and_are_told_to_update(db: Session) -> None:
    org = Organization(name="acme", slug="acme")
    db.add(org)
    db.flush()
    created = domain_service.add_domain(
        db, organization_id=org.id, raw_domain="a.example", settings=SETTINGS
    )
    resolver = FakeResolver()
    resolver.set("_dmarc.a.example", f"v=DMARC1; p=reject; rua=mailto:sec@a.example,mailto:{OLD}")
    resolver.set(f"a.example._report._dmarc.{SETTINGS.reporting_domain}", "v=DMARC1")

    reporting_addresses.set_current(db, NEW, actor=_admin(db), settings=SETTINGS)
    summary = domain_service.run_dns_check(
        db,
        organization_id=org.id,
        domain_id=created.domain.id,
        resolver=resolver,
        settings=SETTINGS,
    )

    assert summary.verified and created.domain.status == DomainStatus.ACTIVE
    setup = domain_service.get_reporting_setup(
        db, organization_id=org.id, domain_id=created.domain.id, settings=SETTINGS
    )
    assert setup.reporting_address == NEW
    assert not setup.dns_record_detected  # the current address is not published yet
    assert setup.dmarc_instruction.value == (
        f"v=DMARC1; p=reject; rua=mailto:sec@a.example,mailto:{NEW}"
    )
    assert "address has changed" in setup.dmarc_instruction.note
    assert setup.tls_rpt_instruction.value == f"v=TLSRPTv1; rua=mailto:{NEW}"
    assert setup.authorization_instruction.name == "a.example._report._dmarc.new-reports.example"


def test_collector_accepts_old_and_new_addresses(
    session_factory: sessionmaker[Session], tmp_path: Path
) -> None:
    harness = Harness(session_factory, tmp_path)
    harness.onboard("tenant-a", "a.example")  # verified with the old address
    with session_factory() as db:
        reporting_addresses.set_current(db, NEW, actor=_admin(db), settings=harness.settings)
        db.commit()

    harness.source.add(1, build_email(delivered_to=[OLD]))
    harness.source.add(2, build_email(delivered_to=[NEW]))
    harness.source.add(3, build_email(delivered_to=["reports@someone-else.example"]))
    harness.collector.poll_once()

    with session_factory() as db:
        ingestions = db.scalars(select(EmailIngestion).order_by(EmailIngestion.imap_uid)).all()
        assert [(i.status, i.error_code) for i in ingestions] == [
            (IngestionStatus.EXTRACTED, None),
            (IngestionStatus.EXTRACTED, None),
            (IngestionStatus.UNMATCHED, "unknown_recipient"),
        ]


def test_only_platform_admins_can_change_it(api: ApiHarness) -> None:
    owner = api.signup("owner@acme.example", "Acme")
    assert owner.get(f"{API}/platform/reporting-address").status_code == 403
    assert owner.put(f"{API}/platform/reporting-address", json={"address": NEW}).status_code == 403

    admin: TestClient = api.signup("root@platform.example", "Root")
    _promote(api, "root@platform.example")
    assert admin.get(f"{API}/platform/reporting-address").json()["previous"] == []

    resp = admin.put(f"{API}/platform/reporting-address", json={"address": NEW})
    assert resp.status_code == 200, resp.text
    assert resp.json()["current"] == NEW and len(resp.json()["previous"]) == 1
    assert admin.put(f"{API}/platform/reporting-address", json={"address": "x"}).status_code == 400
