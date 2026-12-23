"""Domain onboarding and DNS endpoints (plan §9 "Domains and DNS").

Every route resolves the domain through the caller's current organization, so a
domain of another tenant is indistinguishable from a missing one (404).
DNS is only ever read; nothing here changes DNS.
"""

import uuid
from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import DbSession, require
from app.core.config import get_settings
from app.core.rate_limit import RateLimiter, get_rate_limiter
from app.database.models import DnsCheck, Domain
from app.schemas.domains import (
    AddDomainRequest,
    DnsCheckOut,
    DnsRecordInstruction,
    DomainCreatedOut,
    DomainOut,
    EmailHealthOut,
    FindingOut,
    PolicyGuideOut,
    ReportingSetupOut,
)
from app.services import domain_service, policy_guide
from app.services.dns.instructions import DnsInstruction
from app.services.dns.resolver import DnsPythonResolver, TxtResolver
from app.services.domain_service import ReportingSetup
from app.services.org_service import OrgContext
from app.services.permissions import Permission

router = APIRouter(prefix="/domains", tags=["domains"])

Limiter = Annotated[RateLimiter, Depends(get_rate_limiter)]
Viewer = Annotated[OrgContext, Depends(require(Permission.DOMAINS_VIEW))]
Manager = Annotated[OrgContext, Depends(require(Permission.DOMAINS_MANAGE))]
Owner = Annotated[OrgContext, Depends(require(Permission.DOMAINS_DELETE))]
Checker = Annotated[OrgContext, Depends(require(Permission.DNS_CHECK_RUN))]
Reader = Annotated[OrgContext, Depends(require(Permission.REPORTS_VIEW))]  # report data


def get_resolver() -> TxtResolver:
    return DnsPythonResolver(get_settings().dns_timeout_seconds)


Resolver = Annotated[TxtResolver, Depends(get_resolver)]


def _domain_out(domain: Domain) -> DomainOut:
    return DomainOut(
        id=domain.id,
        domain_name=domain.domain_name,
        status=domain.status,
        dmarc_policy=domain.dmarc_policy,
        subdomain_policy=domain.subdomain_policy,
        pct=domain.pct,
        dns_checked_at=domain.dns_checked_at,
        created_at=domain.created_at,
    )


def _instruction(item: DnsInstruction) -> DnsRecordInstruction:
    return DnsRecordInstruction(
        record_type=item.record_type,
        name=item.name,
        value=item.value,
        publisher=item.publisher,
        note=item.note,
    )


def _setup_out(setup: ReportingSetup) -> ReportingSetupOut:
    return ReportingSetupOut(
        domain_name=setup.domain_name,
        reporting_address=setup.reporting_address,
        dmarc_status=setup.dmarc_status,
        authorization_status=setup.authorization_status,
        dmarc_record=_instruction(setup.dmarc_instruction),
        authorization_record=_instruction(setup.authorization_instruction),
        tls_rpt_record=_instruction(setup.tls_rpt_instruction),
        dns_record_detected=setup.dns_record_detected,
        verified=setup.verified,
        reports_received=setup.reports_received,
        last_checked_at=setup.last_checked_at,
    )


def _check_out(check: DnsCheck) -> DnsCheckOut:
    return DnsCheckOut(
        check_type=check.check_type,
        queried_name=check.queried_name,
        status=check.status,
        value=check.value,
        detail=check.detail,
        findings=[FindingOut.model_validate(f) for f in check.findings or []],
        checked_at=check.checked_at,
    )


def _setup(db: DbSession, ctx: OrgContext, domain_id: uuid.UUID) -> ReportingSetupOut:
    return _setup_out(
        domain_service.get_reporting_setup(
            db, organization_id=ctx.organization.id, domain_id=domain_id
        )
    )


@router.post("", status_code=status.HTTP_201_CREATED, response_model=DomainCreatedOut)
def add_domain(
    body: AddDomainRequest, ctx: Manager, db: DbSession, resolver: Resolver, limiter: Limiter
) -> DomainCreatedOut:
    limiter.hit("domain-add", str(ctx.organization.id), limit=30, window_seconds=3600)
    created = domain_service.add_domain(
        db, organization_id=ctx.organization.id, raw_domain=body.domain, actor_user_id=ctx.user.id
    )
    db.commit()  # the domain exists even if the first DNS lookup fails
    domain_service.run_dns_check(
        db, organization_id=ctx.organization.id, domain_id=created.domain.id, resolver=resolver
    )
    db.commit()
    return DomainCreatedOut(
        domain=_domain_out(created.domain), setup=_setup(db, ctx, created.domain.id)
    )


@router.get("", response_model=list[DomainOut])
def list_domains(ctx: Viewer, db: DbSession) -> list[DomainOut]:
    return [_domain_out(d) for d in domain_service.list_domains(db, ctx.organization.id)]


@router.get("/{domain_id}", response_model=DomainOut)
def get_domain(domain_id: uuid.UUID, ctx: Viewer, db: DbSession) -> DomainOut:
    return _domain_out(domain_service.get_domain(db, ctx.organization.id, domain_id))


@router.delete("/{domain_id}", status_code=status.HTTP_204_NO_CONTENT)
def disable_domain(domain_id: uuid.UUID, ctx: Manager, db: DbSession) -> Response:
    domain_service.disable_domain(
        db, organization_id=ctx.organization.id, domain_id=domain_id, actor_user_id=ctx.user.id
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/{domain_id}/permanent", status_code=status.HTTP_204_NO_CONTENT)
def delete_domain(domain_id: uuid.UUID, ctx: Owner, db: DbSession) -> Response:
    domain_service.delete_domain(
        db, organization_id=ctx.organization.id, domain_id=domain_id, actor_user_id=ctx.user.id
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{domain_id}/enable", response_model=ReportingSetupOut)
def enable_domain(
    domain_id: uuid.UUID, ctx: Manager, db: DbSession, resolver: Resolver, limiter: Limiter
) -> ReportingSetupOut:
    domain_service.get_domain(db, ctx.organization.id, domain_id)  # 404 before rate limiting
    limiter.hit("dns-check", str(domain_id), limit=10, window_seconds=900)
    domain_service.enable_domain(
        db, organization_id=ctx.organization.id, domain_id=domain_id, actor_user_id=ctx.user.id
    )
    db.commit()  # enabled even if the DNS lookup below fails
    domain_service.run_dns_check(
        db, organization_id=ctx.organization.id, domain_id=domain_id, resolver=resolver
    )
    db.commit()
    return _setup(db, ctx, domain_id)


@router.post("/{domain_id}/dns-check", response_model=ReportingSetupOut)
def run_dns_check(
    domain_id: uuid.UUID, ctx: Checker, db: DbSession, resolver: Resolver, limiter: Limiter
) -> ReportingSetupOut:
    domain_service.get_domain(db, ctx.organization.id, domain_id)  # 404 before rate limiting
    limiter.hit("dns-check", str(domain_id), limit=10, window_seconds=900)
    domain_service.run_dns_check(
        db, organization_id=ctx.organization.id, domain_id=domain_id, resolver=resolver
    )
    db.commit()
    return _setup(db, ctx, domain_id)


@router.get("/{domain_id}/dns-checks", response_model=list[DnsCheckOut])
def list_dns_checks(
    domain_id: uuid.UUID,
    ctx: Viewer,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[DnsCheckOut]:
    checks = domain_service.list_dns_checks(db, ctx.organization.id, domain_id, limit=limit)
    return [_check_out(c) for c in checks]


@router.get("/{domain_id}/email-health", response_model=EmailHealthOut)
def email_health(domain_id: uuid.UUID, ctx: Viewer, db: DbSession) -> EmailHealthOut:
    health = domain_service.get_email_health(db, ctx.organization.id, domain_id)
    return EmailHealthOut(
        spf=_check_out(health.spf) if health.spf else None,
        dkim=[_check_out(c) for c in health.dkim],
    )


@router.get("/{domain_id}/policy-guide", response_model=PolicyGuideOut)
def get_policy_guide(domain_id: uuid.UUID, ctx: Reader, db: DbSession) -> PolicyGuideOut:
    guide = policy_guide.build(db, ctx.organization.id, domain_id)
    return PolicyGuideOut(
        **asdict(guide),
        window_days=policy_guide.WINDOW_DAYS,
        min_days=policy_guide.MIN_DAYS,
        pass_target=policy_guide.PASS_TARGET,
    )


@router.get("/{domain_id}/reporting-setup", response_model=ReportingSetupOut)
def reporting_setup(domain_id: uuid.UUID, ctx: Viewer, db: DbSession) -> ReportingSetupOut:
    return _setup(db, ctx, domain_id)


@router.post("/{domain_id}/reporting-endpoint/rotate", response_model=ReportingSetupOut)
def rotate_reporting_endpoint(
    domain_id: uuid.UUID, ctx: Manager, db: DbSession
) -> ReportingSetupOut:
    domain_service.rotate_reporting_endpoint(
        db, organization_id=ctx.organization.id, domain_id=domain_id, actor_user_id=ctx.user.id
    )
    db.commit()
    return _setup(db, ctx, domain_id)
