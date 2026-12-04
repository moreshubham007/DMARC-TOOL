"""Database-level guarantees: tenant-safe foreign keys, uniqueness/idempotency
constraints and CHECK constraints. Each test runs in a rolled-back transaction."""

import secrets
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from ipaddress import IPv4Address
from typing import TypeVar

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

from app.database.models import (
    Attachment,
    AuditLog,
    AuthResult,
    DmarcRecord,
    DmarcReport,
    DnsCheck,
    Domain,
    EmailIngestion,
    MailboxAccount,
    Organization,
    OrganizationMember,
    ProcessingJob,
    ReportingEndpoint,
    User,
)
from app.database.models.enums import (
    AuthMethod,
    AuthResultValue,
    Disposition,
    DmarcPolicy,
    DnsCheckStatus,
    DnsCheckType,
    EndpointStatus,
    IngestionStatus,
    JobTaskType,
    MemberRole,
    PolicyEvalResult,
    SpfScope,
)

pytestmark = pytest.mark.integration

T0 = datetime(2026, 1, 1, tzinfo=UTC)
T = TypeVar("T")


# --- helpers


@contextmanager
def violates(db: Session, constraint_prefix: str) -> Iterator[None]:
    """Assert the block fails with an IntegrityError on the named constraint.

    Prefix match because PostgreSQL names longer than 63 chars are truncated.
    """
    with pytest.raises(IntegrityError) as exc:
        with db.begin_nested():
            yield
            db.flush()
    name = exc.value.orig.diag.constraint_name  # type: ignore[union-attr]
    assert name is not None and name.startswith(constraint_prefix), name


def add(db: Session, obj: T) -> T:
    db.add(obj)
    db.flush()
    return obj


def make_org(db: Session, slug: str) -> Organization:
    return add(db, Organization(name=slug.title(), slug=slug))


def make_domain(db: Session, org: Organization, name: str = "example.com") -> Domain:
    return add(db, Domain(organization_id=org.id, domain_name=name))


def token_hash() -> str:
    return secrets.token_hex(32)


def make_endpoint(db: Session, org_id: uuid.UUID, domain_id: uuid.UUID) -> ReportingEndpoint:
    return add(
        db,
        ReportingEndpoint(
            organization_id=org_id, domain_id=domain_id, recipient_token_hash=token_hash()
        ),
    )


def make_mailbox(db: Session) -> MailboxAccount:
    return add(
        db,
        MailboxAccount(
            name=f"central-{uuid.uuid4().hex[:8]}",
            host="imap.example.net",
            username="reports@example.net",
            credential_ref="env:IMAP_PASSWORD",
        ),
    )


def make_ingestion(
    db: Session,
    mailbox: MailboxAccount,
    endpoint: ReportingEndpoint | None,
    uid: int = 1,
) -> EmailIngestion:
    return add(
        db,
        EmailIngestion(
            mailbox_account_id=mailbox.id,
            organization_id=endpoint.organization_id if endpoint else None,
            reporting_endpoint_id=endpoint.id if endpoint else None,
            imap_folder="INBOX",
            imap_uidvalidity=1,
            imap_uid=uid,
            status=IngestionStatus.RECEIVED if endpoint else IngestionStatus.UNMATCHED,
        ),
    )


def make_attachment(db: Session, ingestion: EmailIngestion, sha: str | None = None) -> Attachment:
    assert ingestion.organization_id is not None
    return add(
        db,
        Attachment(
            organization_id=ingestion.organization_id,
            ingestion_id=ingestion.id,
            sha256=sha or secrets.token_hex(32),
            size_bytes=1234,
        ),
    )


def make_report(
    db: Session,
    org_id: uuid.UUID,
    domain_id: uuid.UUID,
    attachment_id: uuid.UUID,
    external_id: str = "report-1",
) -> DmarcReport:
    return add(
        db,
        DmarcReport(
            organization_id=org_id,
            domain_id=domain_id,
            attachment_id=attachment_id,
            external_report_id=external_id,
            reporter_org="google.com",
            date_begin=T0,
            date_end=T0 + timedelta(days=1),
            policy_domain="example.com",
            policy_p=DmarcPolicy.NONE,
        ),
    )


def make_record(db: Session, org_id: uuid.UUID, report_id: uuid.UUID) -> DmarcRecord:
    return add(
        db,
        DmarcRecord(
            organization_id=org_id,
            report_id=report_id,
            source_ip=IPv4Address("192.0.2.10"),
            message_count=5,
            header_from="example.com",
            disposition=Disposition.NONE,
            eval_dkim=PolicyEvalResult.PASS,
            eval_spf=PolicyEvalResult.FAIL,
            derived_dmarc_pass=True,
        ),
    )


@pytest.fixture
def tenant_a(db: Session) -> tuple[Organization, Domain, ReportingEndpoint]:
    org = make_org(db, "tenant-a")
    dom = make_domain(db, org, "a.example")
    return org, dom, make_endpoint(db, org.id, dom.id)


@pytest.fixture
def tenant_b(db: Session) -> tuple[Organization, Domain, ReportingEndpoint]:
    org = make_org(db, "tenant-b")
    dom = make_domain(db, org, "b.example")
    return org, dom, make_endpoint(db, org.id, dom.id)


# --- happy path


def test_full_tenant_graph_persists(db: Session, tenant_a) -> None:  # type: ignore[no-untyped-def]
    org, dom, ep = tenant_a
    user = add(db, User(email="owner@a.example", password_hash="argon2id$placeholder"))
    add(db, OrganizationMember(organization_id=org.id, user_id=user.id, role=MemberRole.OWNER))
    ing = make_ingestion(db, make_mailbox(db), ep)
    att = make_attachment(db, ing)
    rep = make_report(db, org.id, dom.id, att.id)
    rec = make_record(db, org.id, rep.id)
    add(
        db,
        AuthResult(
            organization_id=org.id,
            record_id=rec.id,
            method=AuthMethod.DKIM,
            domain="a.example",
            result=AuthResultValue.PASS,
            selector="s1",
            aligned=True,
        ),
    )
    add(
        db,
        AuthResult(
            organization_id=org.id,
            record_id=rec.id,
            method=AuthMethod.SPF,
            domain="bounce.esp.example",
            result=AuthResultValue.PASS,
            scope=SpfScope.MFROM,
            aligned=False,
        ),
    )
    add(
        db,
        DnsCheck(
            organization_id=org.id,
            domain_id=dom.id,
            check_type=DnsCheckType.DMARC,
            queried_name="_dmarc.a.example",
            value="v=DMARC1; p=none",
            status=DnsCheckStatus.VALID,
        ),
    )
    add(
        db,
        ProcessingJob(
            organization_id=org.id, attachment_id=att.id, task_type=JobTaskType.PARSE_ATTACHMENT
        ),
    )
    add(
        db,
        AuditLog(
            organization_id=org.id,
            actor_user_id=user.id,
            action="domain.created",
            target_type="domain",
            target_id=dom.id,
            details={"domain": "a.example"},
        ),
    )

    db.expire_all()
    stored = db.get(DmarcRecord, rec.id)
    assert stored is not None
    assert isinstance(stored.id, uuid.UUID)
    assert stored.source_ip == IPv4Address("192.0.2.10")
    assert db.scalar(select(func.count()).select_from(AuthResult)) == 2
    created = db.get(Organization, org.id)
    assert created is not None and created.created_at.tzinfo is not None


# --- tenant isolation


def test_endpoint_cannot_reference_other_tenants_domain(db: Session, tenant_a, tenant_b) -> None:  # type: ignore[no-untyped-def]
    org_b = tenant_b[0]
    # A domain with no endpoint yet, so only the tenant FK can reject the insert.
    domain_a = make_domain(db, tenant_a[0], "fresh.a.example")
    with violates(db, "fk_reporting_endpoints_organization_id_domain_id"):
        db.add(
            ReportingEndpoint(
                organization_id=org_b.id, domain_id=domain_a.id, recipient_token_hash=token_hash()
            )
        )


def test_report_cannot_reference_other_tenants_domain(db: Session, tenant_a, tenant_b) -> None:  # type: ignore[no-untyped-def]
    org_a, _, ep_a = tenant_a
    domain_b = tenant_b[1]
    att = make_attachment(db, make_ingestion(db, make_mailbox(db), ep_a))
    with violates(db, "fk_dmarc_reports_organization_id_domain_id"):
        make_report(db, org_a.id, domain_b.id, att.id)


def test_record_cannot_reference_other_tenants_report(db: Session, tenant_a, tenant_b) -> None:  # type: ignore[no-untyped-def]
    org_a, dom_a, ep_a = tenant_a
    org_b = tenant_b[0]
    att = make_attachment(db, make_ingestion(db, make_mailbox(db), ep_a))
    rep_a = make_report(db, org_a.id, dom_a.id, att.id)
    with violates(db, "fk_dmarc_records_organization_id_report_id"):
        make_record(db, org_b.id, rep_a.id)


def test_ingestion_tenant_must_match_endpoint(db: Session, tenant_a, tenant_b) -> None:  # type: ignore[no-untyped-def]
    ep_a = tenant_a[2]
    org_b = tenant_b[0]
    mailbox = make_mailbox(db)
    with violates(db, "fk_email_ingestion_organization_id_reporting_endpoint"):
        db.add(
            EmailIngestion(
                mailbox_account_id=mailbox.id,
                organization_id=org_b.id,
                reporting_endpoint_id=ep_a.id,
                imap_folder="INBOX",
                imap_uidvalidity=1,
                imap_uid=1,
            )
        )
    with violates(db, "ck_email_ingestion_tenant_matches_endpoint"):
        db.add(
            EmailIngestion(
                mailbox_account_id=mailbox.id,
                organization_id=org_b.id,
                imap_folder="INBOX",
                imap_uidvalidity=1,
                imap_uid=2,
            )
        )


def test_unmatched_ingestion_cannot_have_attachments(db: Session, tenant_a) -> None:  # type: ignore[no-untyped-def]
    org_a = tenant_a[0]
    unmatched = make_ingestion(db, make_mailbox(db), None)
    with violates(db, "fk_attachments_organization_id_ingestion_id"):
        db.add(
            Attachment(
                organization_id=org_a.id,
                ingestion_id=unmatched.id,
                sha256=secrets.token_hex(32),
                size_bytes=1,
            )
        )


def test_organization_with_data_cannot_be_deleted(db: Session, tenant_a) -> None:  # type: ignore[no-untyped-def]
    org_a = tenant_a[0]
    with violates(db, "fk_"):
        db.execute(text("DELETE FROM organizations WHERE id = :id"), {"id": org_a.id})


# --- uniqueness / idempotency


def test_domain_unique_per_organization(db: Session, tenant_a, tenant_b) -> None:  # type: ignore[no-untyped-def]
    org_a = tenant_a[0]
    org_b = tenant_b[0]
    make_domain(db, org_b, "a.example")  # same name in another tenant is allowed
    with violates(db, "uq_domains_organization_id_domain_name"):
        make_domain(db, org_a, "a.example")


def test_only_one_active_endpoint_per_domain(db: Session, tenant_a) -> None:  # type: ignore[no-untyped-def]
    org, dom, active = tenant_a
    with violates(db, "uq_reporting_endpoints_one_active_per_domain"):
        make_endpoint(db, org.id, dom.id)

    # Rotation: revoke the old endpoint, then a new active one is allowed.
    active.status = EndpointStatus.REVOKED
    active.revoked_at = datetime.now(UTC)
    db.flush()
    make_endpoint(db, org.id, dom.id)


def test_recipient_token_hash_is_globally_unique(db: Session, tenant_a, tenant_b) -> None:  # type: ignore[no-untyped-def]
    ep_a = tenant_a[2]
    org_b = tenant_b[0]
    other_domain = make_domain(db, org_b, "c.example")
    with violates(db, "uq_reporting_endpoints_recipient_token_hash"):
        db.add(
            ReportingEndpoint(
                organization_id=org_b.id,
                domain_id=other_domain.id,
                recipient_token_hash=ep_a.recipient_token_hash,
            )
        )


def test_duplicate_membership_rejected(db: Session, tenant_a) -> None:  # type: ignore[no-untyped-def]
    org = tenant_a[0]
    user = add(db, User(email="u@a.example", password_hash="x"))
    add(db, OrganizationMember(organization_id=org.id, user_id=user.id, role=MemberRole.VIEWER))
    with violates(db, "uq_organization_members_organization_id_user_id"):
        db.add(OrganizationMember(organization_id=org.id, user_id=user.id, role=MemberRole.ADMIN))


def test_duplicate_imap_message_rejected(db: Session, tenant_a) -> None:  # type: ignore[no-untyped-def]
    ep = tenant_a[2]
    mailbox = make_mailbox(db)
    make_ingestion(db, mailbox, ep, uid=42)
    with violates(db, "uq_email_ingestion_mailbox_account_id_imap_folder"):
        make_ingestion(db, mailbox, ep, uid=42)


def test_duplicate_attachment_in_same_email_rejected(db: Session, tenant_a) -> None:  # type: ignore[no-untyped-def]
    ing = make_ingestion(db, make_mailbox(db), tenant_a[2])
    sha = secrets.token_hex(32)
    make_attachment(db, ing, sha)
    with violates(db, "uq_attachments_ingestion_id_sha256"):
        make_attachment(db, ing, sha)


def test_same_report_from_different_email_is_deduplicated(db: Session, tenant_a) -> None:  # type: ignore[no-untyped-def]
    org, dom, ep = tenant_a
    mailbox = make_mailbox(db)
    first = make_attachment(db, make_ingestion(db, mailbox, ep, uid=1))
    second = make_attachment(db, make_ingestion(db, mailbox, ep, uid=2))
    make_report(db, org.id, dom.id, first.id)
    with violates(db, "uq_dmarc_reports_identity"):
        make_report(db, org.id, dom.id, second.id)
    make_report(db, org.id, dom.id, second.id, external_id="report-2")  # different report: OK


# --- check constraints


def test_domain_name_must_be_lowercase(db: Session, tenant_a) -> None:  # type: ignore[no-untyped-def]
    with violates(db, "ck_domains_domain_name_lowercase"):
        make_domain(db, tenant_a[0], "Example.COM")


def test_user_email_must_be_lowercase(db: Session) -> None:
    with violates(db, "ck_users_email_lowercase"):
        db.add(User(email="Owner@Example.com", password_hash="x"))


def test_pct_range(db: Session, tenant_a) -> None:  # type: ignore[no-untyped-def]
    dom = tenant_a[1]
    with violates(db, "ck_domains_pct_range"):
        dom.pct = 101
        db.flush()


def test_token_hash_format(db: Session, tenant_a) -> None:  # type: ignore[no-untyped-def]
    org = tenant_a[0]
    dom = make_domain(db, org, "d.example")
    with violates(db, "ck_reporting_endpoints_recipient_token_hash_format"):
        db.add(
            ReportingEndpoint(
                organization_id=org.id,
                domain_id=dom.id,
                recipient_token_hash="raw-token-not-a-hash",
            )
        )


def test_revoked_endpoint_requires_revoked_at(db: Session, tenant_a) -> None:  # type: ignore[no-untyped-def]
    ep = tenant_a[2]
    with violates(db, "ck_reporting_endpoints_revoked_at_matches_status"):
        ep.status = EndpointStatus.REVOKED
        db.flush()


def test_invalid_enum_value_rejected_by_database(db: Session, tenant_a) -> None:  # type: ignore[no-untyped-def]
    org = tenant_a[0]
    user = add(db, User(email="v@a.example", password_hash="x"))
    with violates(db, "ck_organization_members_role"):
        db.execute(
            text(
                "INSERT INTO organization_members (organization_id, user_id, role) "
                "VALUES (:o, :u, 'superuser')"
            ),
            {"o": org.id, "u": user.id},
        )


def test_report_date_range(db: Session, tenant_a) -> None:  # type: ignore[no-untyped-def]
    org, dom, ep = tenant_a
    att = make_attachment(db, make_ingestion(db, make_mailbox(db), ep))
    with violates(db, "ck_dmarc_reports_date_range"):
        rep = make_report(db, org.id, dom.id, att.id)
        rep.date_end = T0 - timedelta(days=1)
        db.flush()


def test_selector_only_for_dkim(db: Session, tenant_a) -> None:  # type: ignore[no-untyped-def]
    org, dom, ep = tenant_a
    att = make_attachment(db, make_ingestion(db, make_mailbox(db), ep))
    rec = make_record(db, org.id, make_report(db, org.id, dom.id, att.id).id)
    with violates(db, "ck_auth_results_selector_dkim_only"):
        db.add(
            AuthResult(
                organization_id=org.id,
                record_id=rec.id,
                method=AuthMethod.SPF,
                domain="a.example",
                result=AuthResultValue.PASS,
                selector="s1",
            )
        )


def test_source_ip_must_be_valid_inet(db: Session, tenant_a) -> None:  # type: ignore[no-untyped-def]
    org, dom, ep = tenant_a
    att = make_attachment(db, make_ingestion(db, make_mailbox(db), ep))
    rep = make_report(db, org.id, dom.id, att.id)
    with pytest.raises(DataError):
        with db.begin_nested():
            db.execute(
                text(
                    "INSERT INTO dmarc_records (organization_id, report_id, source_ip, "
                    "message_count, header_from, disposition, derived_dmarc_pass) "
                    "VALUES (:o, :r, 'not-an-ip', 1, 'a.example', 'none', false)"
                ),
                {"o": org.id, "r": rep.id},
            )
