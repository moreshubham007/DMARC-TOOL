"""Domain onboarding, reporting endpoints and DNS verification (plan §6).

Every function is tenant-scoped: it takes the caller's organization_id and only
touches rows of that organization. A domain of another tenant raises NotFoundError,
exactly like a missing one.

Functions flush but never commit; the caller (API request / worker task) owns the
transaction.
"""

import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, delete, exists, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.database.models import (
    AiExplanation,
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
    AuthMethod,
    DnsCheckStatus,
    DnsCheckType,
    DomainStatus,
    EndpointStatus,
    IngestionStatus,
)
from app.services import billing_service, reporting_addresses, reporting_tokens
from app.services.audit import record_audit
from app.services.dns.checks import (
    DnsCheckOutcome,
    authorization_query_name,
    check_dmarc,
    check_report_authorization,
)
from app.services.dns.dkim import check_dkim, is_valid_selector
from app.services.dns.dmarc_record import parse_dmarc_record
from app.services.dns.instructions import (
    DnsInstruction,
    build_authorization_instruction,
    build_dmarc_instruction,
    build_tls_rpt_instruction,
)
from app.services.dns.resolver import TxtResolver
from app.services.dns.spf import check_spf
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
class EmailHealth:
    """The latest SPF check and the DKIM checks made with it (same checked_at)."""

    spf: DnsCheck | None
    dkim: list[DnsCheck]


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
    return DomainCreated(domain, endpoint, reporting_addresses.current(db, settings))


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
    return DomainCreated(domain, endpoint, reporting_addresses.current(db, settings))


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
    reports, records, auth results, emails, attachments, jobs, endpoints, DNS history and
    its AI explanation.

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
        delete(AiExplanation).where(
            AiExplanation.organization_id == org, AiExplanation.domain_id == domain_id
        ),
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
    accepted = reporting_addresses.accepted(db, settings)

    dmarc = check_dmarc(resolver, domain.domain_name)
    rua = dmarc.record.rua_addresses() if dmarc.record is not None else []
    # The current address, or an earlier one still accepted while the customer updates DNS.
    published = next((a for a in accepted if a in rua), None)
    authorization = check_report_authorization(
        resolver, domain.domain_name, reporting_addresses.domain_of(published or accepted[0])
    )
    now = datetime.now(UTC)
    # Informational: SPF and DKIM never change whether a domain is verified.
    spf = check_spf(resolver, domain.domain_name)
    dkim = [
        check_dkim(resolver, selector, signer)
        for selector, signer in dkim_selectors_seen(db, organization_id, domain, now)
    ]
    for outcome in (dmarc, authorization, spf, *dkim):
        db.add(
            DnsCheck(
                organization_id=organization_id,
                domain_id=domain.id,
                check_type=outcome.check_type,
                queried_name=outcome.queried_name,
                value=outcome.value,
                status=outcome.status,
                detail=outcome.detail,
                findings=[asdict(f) for f in outcome.findings] or None,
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

    address_published = published is not None
    verified = address_published and authorization.status == DnsCheckStatus.VALID
    if domain.status != DomainStatus.DISABLED:
        if verified:
            domain.status = DomainStatus.ACTIVE
        elif not (dmarc.is_transient or authorization.is_transient):
            domain.status = DomainStatus.PENDING
    db.flush()
    return DnsCheckSummary(dmarc, authorization, address_published, verified)


DKIM_SELECTOR_WINDOW = timedelta(days=30)
MAX_DKIM_SELECTORS = 10


def dkim_selectors_seen(
    db: Session, organization_id: uuid.UUID, domain: Domain, now: datetime
) -> list[tuple[str, str]]:
    """(selector, signing domain) pairs in this domain's recent reports, busiest first.

    Only signatures by the domain itself or its subdomains: a key at a sending service's
    own domain (d=sendgrid.net) is not the customer's to fix.
    """
    name = domain.domain_name
    signer = func.lower(AuthResult.domain)
    rows = db.execute(
        select(func.lower(AuthResult.selector), signer)
        .join(
            DmarcRecord,
            and_(
                DmarcRecord.organization_id == AuthResult.organization_id,
                DmarcRecord.id == AuthResult.record_id,
            ),
        )
        .join(
            DmarcReport,
            and_(
                DmarcReport.organization_id == DmarcRecord.organization_id,
                DmarcReport.id == DmarcRecord.report_id,
            ),
        )
        .where(
            AuthResult.organization_id == organization_id,
            AuthResult.method == AuthMethod.DKIM,
            AuthResult.selector.is_not(None),
            DmarcReport.domain_id == domain.id,
            DmarcReport.date_begin >= now - DKIM_SELECTOR_WINDOW,
            or_(signer == name, signer.endswith(f".{name}", autoescape=True)),
        )
        .group_by(func.lower(AuthResult.selector), signer)
        .order_by(func.sum(DmarcRecord.message_count).desc())
        .limit(MAX_DKIM_SELECTORS * 2)  # room for selectors that fail validation
    ).all()
    valid = [(sel, d.rstrip(".")) for sel, d in rows if sel and is_valid_selector(sel)]
    return valid[:MAX_DKIM_SELECTORS]


# --------------------------------------------------------------------------- queries


def latest_check(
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


def get_email_health(db: Session, organization_id: uuid.UUID, domain_id: uuid.UUID) -> EmailHealth:
    get_domain(db, organization_id, domain_id)
    spf = latest_check(db, organization_id, domain_id, DnsCheckType.SPF)
    if spf is None:
        return EmailHealth(None, [])
    dkim = db.scalars(
        select(DnsCheck)
        .where(
            DnsCheck.organization_id == organization_id,
            DnsCheck.domain_id == domain_id,
            DnsCheck.check_type == DnsCheckType.DKIM,
            DnsCheck.checked_at == spf.checked_at,
        )
        .order_by(DnsCheck.queried_name)
    ).all()
    return EmailHealth(spf, list(dkim))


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
    accepted = reporting_addresses.accepted(db, settings)
    address = accepted[0]

    dmarc_check = latest_check(db, organization_id, domain_id, DnsCheckType.DMARC)
    auth_check = latest_check(db, organization_id, domain_id, DnsCheckType.REPORT_AUTHORIZATION)
    dmarc = _stored_outcome(dmarc_check)
    authorization = _stored_outcome(auth_check)

    dmarc_instruction, detected = build_dmarc_instruction(
        dmarc, address, tuple(reporting_addresses.domain_of(a) for a in accepted)
    )
    if dmarc is None:
        dmarc_instruction = DnsInstruction(
            dmarc_instruction.record_type,
            f"_dmarc.{domain.domain_name}",
            dmarc_instruction.value,
            dmarc_instruction.publisher,
            dmarc_instruction.note,
        )
    auth_instruction = build_authorization_instruction(
        authorization,
        authorization_query_name(domain.domain_name, reporting_addresses.domain_of(address)),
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
