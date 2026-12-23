"""Domain onboarding, reporting endpoints and DNS verification (plan §6).

Every function is tenant-scoped: it takes the caller's organization_id and only
touches rows of that organization. A domain of another tenant raises NotFoundError,
exactly like a missing one.

Functions flush but never commit; the caller (API request / worker task) owns the
transaction.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import delete, exists, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.database.models import (
    Attachment,
    AuthResult,
    DmarcRecord,
    DmarcReport,
    DnsCheck,
    Domain,
    EmailIngestion,
    ProcessingJob,
    ReportingEndpoint,
    TlsReport,
)
from app.database.models.enums import (
    DnsCheckStatus,
    DnsCheckType,
    DomainStatus,
    EndpointStatus,
    IngestionStatus,
)
from app.services import billing_service, reporting_tokens
from app.services.audit import record_audit
from app.services.dns.checks import (
    DnsCheckOutcome,
    authorization_query_name,
    check_dmarc,
    check_report_authorization,
)
from app.services.dns.dmarc_record import parse_dmarc_record
from app.services.dns.instructions import (
    DnsInstruction,
    build_authorization_instruction,
    build_dmarc_instruction,
    build_tls_rpt_instruction,
)
from app.services.dns.resolver import TxtResolver
from app.services.domain_names import normalize_domain
from app.services.errors import ConflictError, NotFoundError

# --------------------------------------------------------------------------- results


@dataclass(frozen=True)
class DomainCreated:
    domain: Domain
    endpoint: ReportingEndpoint
    reporting_address: str


@dataclass(frozen=True)
class DnsCheckSummary:
    dmarc: DnsCheckOutcome
    authorization: DnsCheckOutcome
    address_published: bool
    verified: bool


@dataclass(frozen=True)
class ReportingSetup:
    domain_name: str
    reporting_address: str
    dmarc_status: DnsCheckStatus | None
    authorization_status: DnsCheckStatus | None
    dmarc_instruction: DnsInstruction
    authorization_instruction: DnsInstruction
    tls_rpt_instruction: DnsInstruction
    dns_record_detected: bool  # our address is in the published rua
    verified: bool  # DNS side fully configured
    reports_received: bool  # at least one email for this domain was accepted
    last_checked_at: datetime | None


# --------------------------------------------------------------------------- helpers


def _secret(settings: Settings) -> bytes:
    return settings.reporting_token_secret.get_secret_value().encode("utf-8")


def reporting_address(endpoint: ReportingEndpoint, settings: Settings | None = None) -> str:
    """The shared address every customer publishes; the endpoint is kept for history."""
    settings = settings or get_settings()
    return reporting_tokens.shared_address(settings.reporting_local_part, settings.reporting_domain)


def get_domain(db: Session, organization_id: uuid.UUID, domain_id: uuid.UUID) -> Domain:
    domain = db.scalar(
        select(Domain).where(Domain.organization_id == organization_id, Domain.id == domain_id)
    )
    if domain is None:
        raise NotFoundError("Domain not found.")
    return domain


def list_domains(db: Session, organization_id: uuid.UUID) -> list[Domain]:
    return list(
        db.scalars(
            select(Domain)
            .where(Domain.organization_id == organization_id)
            .order_by(Domain.domain_name)
        )
    )


def get_active_endpoint(
    db: Session, organization_id: uuid.UUID, domain_id: uuid.UUID
) -> ReportingEndpoint:
    endpoint = db.scalar(
        select(ReportingEndpoint).where(
            ReportingEndpoint.organization_id == organization_id,
            ReportingEndpoint.domain_id == domain_id,
            ReportingEndpoint.status == EndpointStatus.ACTIVE,
        )
    )
    if endpoint is None:
        raise NotFoundError("Domain has no active reporting address.")
    return endpoint


def _create_endpoint(db: Session, domain: Domain, settings: Settings) -> ReportingEndpoint:
    endpoint_id = uuid.uuid4()
    token = reporting_tokens.derive_token(_secret(settings), endpoint_id)
    endpoint = ReportingEndpoint(
        id=endpoint_id,
        organization_id=domain.organization_id,
        domain_id=domain.id,
        recipient_token_hash=reporting_tokens.hash_token(token),
        status=EndpointStatus.ACTIVE,
    )
    db.add(endpoint)
    db.flush()
    return endpoint


# --------------------------------------------------------------------------- commands


def add_domain(
    db: Session,
    *,
    organization_id: uuid.UUID,
    raw_domain: str,
    actor_user_id: uuid.UUID | None = None,
    settings: Settings | None = None,
) -> DomainCreated:
    """Validate, normalize and add a domain with a fresh reporting endpoint.

    DNS discovery is a separate step (`run_dns_check`), normally queued right after.
    """
    settings = settings or get_settings()
    name = normalize_domain(raw_domain)
    billing_service.enforce_domain_limit(db, organization_id)

    duplicate = db.scalar(
        select(
            exists().where(Domain.organization_id == organization_id, Domain.domain_name == name)
        )
    )
    if duplicate:
        raise ConflictError(f"{name} is already added to this organization.")

    domain = Domain(organization_id=organization_id, domain_name=name)
    try:
        with db.begin_nested():
            db.add(domain)
            db.flush()
    except IntegrityError as exc:  # concurrent insert of the same domain
        raise ConflictError(f"{name} is already added to this organization.") from exc

    endpoint = _create_endpoint(db, domain, settings)
    record_audit(
        db,
        action="domain.created",
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        target_type="domain",
        target_id=domain.id,
        details={"domain_name": name},
    )
    return DomainCreated(domain, endpoint, reporting_address(endpoint, settings))


def rotate_reporting_endpoint(
    db: Session,
    *,
    organization_id: uuid.UUID,
    domain_id: uuid.UUID,
    actor_user_id: uuid.UUID | None = None,
    settings: Settings | None = None,
) -> DomainCreated:
    """Revoke the current reporting address and issue a new one.

    Mail sent to the old address no longer resolves to this domain. The domain returns
    to PENDING until the customer publishes the new address.
    """
    settings = settings or get_settings()
    domain = get_domain(db, organization_id, domain_id)
    if domain.status == DomainStatus.DISABLED:
        raise ConflictError("This domain is disabled.")
    current = get_active_endpoint(db, organization_id, domain_id)

    current.status = EndpointStatus.REVOKED
    current.revoked_at = datetime.now(UTC)
    db.flush()  # free the "one active endpoint per domain" slot before inserting

    endpoint = _create_endpoint(db, domain, settings)
    if domain.status == DomainStatus.ACTIVE:
        domain.status = DomainStatus.PENDING
    record_audit(
        db,
        action="reporting_endpoint.rotated",
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        target_type="domain",
        target_id=domain.id,
        details={"revoked_endpoint_id": str(current.id), "new_endpoint_id": str(endpoint.id)},
    )
    db.flush()
    return DomainCreated(domain, endpoint, reporting_address(endpoint, settings))


def disable_domain(
    db: Session,
    *,
    organization_id: uuid.UUID,
    domain_id: uuid.UUID,
    actor_user_id: uuid.UUID | None = None,
) -> Domain:
    """Stop accepting reports for a domain. History is kept (plan §5.3: no cascading
    deletion without an explicit retention workflow). The collector already refuses
    mail for disabled domains."""
    domain = get_domain(db, organization_id, domain_id)
    if domain.status != DomainStatus.DISABLED:
        domain.status = DomainStatus.DISABLED
        record_audit(
            db,
            action="domain.disabled",
            organization_id=organization_id,
            actor_user_id=actor_user_id,
            target_type="domain",
            target_id=domain.id,
            details={"domain_name": domain.domain_name},
        )
        db.flush()
    return domain


def enable_domain(
    db: Session,
    *,
    organization_id: uuid.UUID,
    domain_id: uuid.UUID,
    actor_user_id: uuid.UUID | None = None,
) -> Domain:
    """Undo `disable_domain`. The domain returns to PENDING, so reports stay refused
    until a DNS check proves ownership again."""
    domain = get_domain(db, organization_id, domain_id)
    if domain.status == DomainStatus.DISABLED:
        domain.status = DomainStatus.PENDING
        record_audit(
            db,
            action="domain.enabled",
            organization_id=organization_id,
            actor_user_id=actor_user_id,
            target_type="domain",
            target_id=domain.id,
            details={"domain_name": domain.domain_name},
        )
        db.flush()
    return domain


def delete_domain(
    db: Session,
    *,
    organization_id: uuid.UUID,
    domain_id: uuid.UUID,
    actor_user_id: uuid.UUID | None = None,
) -> None:
    """Permanently delete a disabled domain and everything received for it: DMARC and TLS
    reports, records, auth results, emails, attachments, jobs, endpoints and DNS history.

    Disabling first is required, so deletion is always a deliberate second step and the
    collector has already stopped accepting mail for the domain. The audit entry
    survives (audit_logs keeps no FK to the domain).
    shortcut: raw attachment files stay on disk; Phase 8 retention cleanup removes them.
    """
    domain = get_domain(db, organization_id, domain_id)
    if domain.status != DomainStatus.DISABLED:
        raise ConflictError("Disable the domain before deleting it.")

    org = organization_id
    endpoints = select(ReportingEndpoint.id).where(
        ReportingEndpoint.organization_id == org, ReportingEndpoint.domain_id == domain_id
    )
    ingestions = select(EmailIngestion.id).where(
        EmailIngestion.organization_id == org, EmailIngestion.reporting_endpoint_id.in_(endpoints)
    )
    attachments = select(Attachment.id).where(
        Attachment.organization_id == org, Attachment.ingestion_id.in_(ingestions)
    )
    reports = select(DmarcReport.id).where(
        DmarcReport.organization_id == org, DmarcReport.domain_id == domain_id
    )
    records = select(DmarcRecord.id).where(
        DmarcRecord.organization_id == org, DmarcRecord.report_id.in_(reports)
    )
    # Children before parents: every FK on this chain is ON DELETE RESTRICT.
    for stmt in (
        delete(AuthResult).where(
            AuthResult.organization_id == org, AuthResult.record_id.in_(records)
        ),
        delete(DmarcRecord).where(DmarcRecord.organization_id == org, DmarcRecord.id.in_(records)),
        delete(DmarcReport).where(DmarcReport.organization_id == org, DmarcReport.id.in_(reports)),
        delete(TlsReport).where(TlsReport.organization_id == org, TlsReport.domain_id == domain_id),
        delete(ProcessingJob).where(
            ProcessingJob.organization_id == org,
            ProcessingJob.attachment_id.in_(attachments)
            | ProcessingJob.ingestion_id.in_(ingestions),
        ),
        delete(Attachment).where(Attachment.organization_id == org, Attachment.id.in_(attachments)),
        delete(EmailIngestion).where(
            EmailIngestion.organization_id == org, EmailIngestion.id.in_(ingestions)
        ),
        delete(ReportingEndpoint).where(
            ReportingEndpoint.organization_id == org, ReportingEndpoint.id.in_(endpoints)
        ),
        delete(DnsCheck).where(DnsCheck.organization_id == org, DnsCheck.domain_id == domain_id),
    ):
        db.execute(stmt.execution_options(synchronize_session=False))
    record_audit(
        db,
        action="domain.deleted",
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        target_type="domain",
        target_id=domain.id,
        details={"domain_name": domain.domain_name},
    )
    db.delete(domain)
    db.flush()


def run_dns_check(
    db: Session,
    *,
    organization_id: uuid.UUID,
    domain_id: uuid.UUID,
    resolver: TxtResolver,
    settings: Settings | None = None,
) -> DnsCheckSummary:
    """Query DNS, store the results as history and update the domain's state.

    Read-only towards DNS: nothing is ever published or changed.
    """
    settings = settings or get_settings()
    domain = get_domain(db, organization_id, domain_id)
    endpoint = get_active_endpoint(db, organization_id, domain_id)
    address = reporting_address(endpoint, settings).lower()

    dmarc = check_dmarc(resolver, domain.domain_name)
    authorization = check_report_authorization(
        resolver, domain.domain_name, settings.reporting_domain
    )
    now = datetime.now(UTC)
    for outcome in (dmarc, authorization):
        db.add(
            DnsCheck(
                organization_id=organization_id,
                domain_id=domain.id,
                check_type=outcome.check_type,
                queried_name=outcome.queried_name,
                value=outcome.value,
                status=outcome.status,
                detail=outcome.detail,
                checked_at=now,
            )
        )

    # Observed policy: update on a definitive answer, keep the last value on transient errors.
    if dmarc.record is not None:
        domain.dmarc_policy = dmarc.record.policy
        domain.subdomain_policy = dmarc.record.subdomain_policy
        domain.pct = dmarc.record.pct
    elif not dmarc.is_transient:
        domain.dmarc_policy = domain.subdomain_policy = domain.pct = None
    domain.dns_checked_at = now

    address_published = dmarc.record is not None and address in dmarc.record.rua_addresses()
    verified = address_published and authorization.status == DnsCheckStatus.VALID
    if domain.status != DomainStatus.DISABLED:
        if verified:
            domain.status = DomainStatus.ACTIVE
        elif not (dmarc.is_transient or authorization.is_transient):
            domain.status = DomainStatus.PENDING
    db.flush()
    return DnsCheckSummary(dmarc, authorization, address_published, verified)


# --------------------------------------------------------------------------- queries


def _latest_check(
    db: Session, organization_id: uuid.UUID, domain_id: uuid.UUID, check_type: DnsCheckType
) -> DnsCheck | None:
    return db.scalar(
        select(DnsCheck)
        .where(
            DnsCheck.organization_id == organization_id,
            DnsCheck.domain_id == domain_id,
            DnsCheck.check_type == check_type,
        )
        .order_by(DnsCheck.checked_at.desc())
        .limit(1)
    )


def list_dns_checks(
    db: Session, organization_id: uuid.UUID, domain_id: uuid.UUID, *, limit: int = 50
) -> list[DnsCheck]:
    get_domain(db, organization_id, domain_id)
    return list(
        db.scalars(
            select(DnsCheck)
            .where(DnsCheck.organization_id == organization_id, DnsCheck.domain_id == domain_id)
            .order_by(DnsCheck.checked_at.desc())
            .limit(min(limit, 200))
        )
    )


def _stored_outcome(check: DnsCheck | None) -> DnsCheckOutcome | None:
    if check is None:
        return None
    record = None
    if check.check_type == DnsCheckType.DMARC and check.status == DnsCheckStatus.VALID:
        record = parse_dmarc_record(check.value or "")
    return DnsCheckOutcome(
        check.check_type, check.queried_name, check.status, check.value, check.detail, record
    )


def get_reporting_setup(
    db: Session,
    *,
    organization_id: uuid.UUID,
    domain_id: uuid.UUID,
    settings: Settings | None = None,
) -> ReportingSetup:
    """Setup page data, based on the most recent stored DNS checks (no live DNS)."""
    settings = settings or get_settings()
    domain = get_domain(db, organization_id, domain_id)
    endpoint = get_active_endpoint(db, organization_id, domain_id)
    address = reporting_address(endpoint, settings)

    dmarc_check = _latest_check(db, organization_id, domain_id, DnsCheckType.DMARC)
    auth_check = _latest_check(db, organization_id, domain_id, DnsCheckType.REPORT_AUTHORIZATION)
    dmarc = _stored_outcome(dmarc_check)
    authorization = _stored_outcome(auth_check)

    dmarc_instruction, detected = build_dmarc_instruction(dmarc, address, settings.reporting_domain)
    if dmarc is None:
        dmarc_instruction = DnsInstruction(
            dmarc_instruction.record_type,
            f"_dmarc.{domain.domain_name}",
            dmarc_instruction.value,
            dmarc_instruction.publisher,
            dmarc_instruction.note,
        )
    auth_instruction = build_authorization_instruction(
        authorization, authorization_query_name(domain.domain_name, settings.reporting_domain)
    )

    reports_received = bool(
        db.scalar(
            select(
                exists().where(
                    EmailIngestion.organization_id == organization_id,
                    EmailIngestion.reporting_endpoint_id == ReportingEndpoint.id,
                    ReportingEndpoint.organization_id == organization_id,
                    ReportingEndpoint.domain_id == domain_id,
                    EmailIngestion.status == IngestionStatus.EXTRACTED,
                )
            )
        )
    )
    return ReportingSetup(
        domain_name=domain.domain_name,
        reporting_address=address,
        dmarc_status=dmarc_check.status if dmarc_check else None,
        authorization_status=auth_check.status if auth_check else None,
        dmarc_instruction=dmarc_instruction,
        authorization_instruction=auth_instruction,
        tls_rpt_instruction=build_tls_rpt_instruction(domain.domain_name, address),
        dns_record_detected=detected,
        verified=domain.status == DomainStatus.ACTIVE,
        reports_received=reports_received,
        last_checked_at=domain.dns_checked_at,
    )


def domains_due_for_recheck(db: Session) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """(organization_id, domain_id) of every non-disabled domain, for scheduled rechecks."""
    rows = db.execute(
        select(Domain.organization_id, Domain.id).where(Domain.status != DomainStatus.DISABLED)
    )
    return [(org_id, domain_id) for org_id, domain_id in rows]
