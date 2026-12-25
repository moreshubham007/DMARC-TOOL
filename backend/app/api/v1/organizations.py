"""Organization, membership and invitation endpoints (plan §9).

The owner-only "danger zone" (audit log, ownership transfer) lives at the bottom.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Response, status

from app.ai import providers
from app.api.deps import CurrentOrg, DbSession, VerifiedAuth, require
from app.core.rate_limit import RateLimiter, get_rate_limiter
from app.database.models import Organization
from app.database.models.enums import MemberRole
from app.schemas.ai import AiSettingsOut, AiTestOut, TestAiRequest, UpdateAiSettingsRequest
from app.schemas.analytics import Page
from app.schemas.auth import Message, OrganizationSummary, TokenRequest
from app.schemas.organizations import (
    AuditLogEntryOut,
    ChangeRoleRequest,
    CurrentOrganization,
    InvitationAccepted,
    InvitationOut,
    InviteRequest,
    MemberOut,
    SwitchOrganizationRequest,
    TransferOwnershipRequest,
    UpdateOrganizationRequest,
)
from app.services import ai_service, org_service
from app.services.email import EmailSender, get_email_sender, send_safely
from app.services.org_service import OrgContext
from app.services.permissions import Permission

router = APIRouter(tags=["organizations"])

Limiter = Annotated[RateLimiter, Depends(get_rate_limiter)]
Mailer = Annotated[EmailSender, Depends(get_email_sender)]
Owner = Annotated[OrgContext, Depends(require(Permission.AUDIT_LOG_VIEW))]
AiManager = Annotated[OrgContext, Depends(require(Permission.AI_MANAGE))]
PageNo = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=org_service.AUDIT_LOG_MAX_PAGE_SIZE)]


def _current(organization: Organization, role: MemberRole) -> CurrentOrganization:
    return CurrentOrganization(
        slug=organization.slug, name=organization.name, status=organization.status, role=role
    )


@router.get("/organizations", response_model=list[OrganizationSummary])
def list_organizations(auth: VerifiedAuth, db: DbSession) -> list[OrganizationSummary]:
    return [
        OrganizationSummary(slug=org.slug, name=org.name, role=role, status=org.status)
        for org, role in org_service.list_user_organizations(db, auth.user.id)
    ]


@router.post(
    "/organizations", status_code=status.HTTP_201_CREATED, response_model=CurrentOrganization
)
def create_organization(
    body: UpdateOrganizationRequest, auth: VerifiedAuth, db: DbSession, limiter: Limiter
) -> CurrentOrganization:
    """Any verified user may create an organization and becomes its owner. It is made
    current, so the caller is working in it immediately."""
    limiter.hit("organization-create", str(auth.user.id), limit=5, window_seconds=3600)
    organization = org_service.create_organization(db, name=body.name, owner=auth.user)
    ctx = org_service.switch_organization(db, auth.session, auth.user, organization.slug)
    db.commit()
    return _current(ctx.organization, ctx.role)


@router.post("/organizations/current", response_model=CurrentOrganization)
def switch_organization(
    body: SwitchOrganizationRequest, auth: VerifiedAuth, db: DbSession
) -> CurrentOrganization:
    ctx = org_service.switch_organization(db, auth.session, auth.user, body.slug)
    db.commit()
    return _current(ctx.organization, ctx.role)


@router.get("/organizations/current", response_model=CurrentOrganization)
def get_current_organization(
    ctx: Annotated[OrgContext, Depends(require(Permission.ORGANIZATION_VIEW))],
) -> CurrentOrganization:
    return _current(ctx.organization, ctx.role)


@router.patch("/organizations/current", response_model=CurrentOrganization)
def update_current_organization(
    body: UpdateOrganizationRequest,
    ctx: Annotated[OrgContext, Depends(require(Permission.ORGANIZATION_UPDATE))],
    db: DbSession,
) -> CurrentOrganization:
    organization = org_service.update_organization(db, ctx, name=body.name)
    db.commit()
    return _current(organization, ctx.role)


def get_ai_client_factory() -> ai_service.AiClientFactory:
    return providers.client_for


AiClients = Annotated[ai_service.AiClientFactory, Depends(get_ai_client_factory)]


@router.get("/organizations/current/ai-settings", response_model=AiSettingsOut)
def get_ai_settings(ctx: AiManager, db: DbSession) -> AiSettingsOut:
    return ai_service.get_ai_settings(db, ctx)


@router.put("/organizations/current/ai-settings", response_model=AiSettingsOut)
def update_ai_settings(
    body: UpdateAiSettingsRequest,
    ctx: AiManager,
    db: DbSession,
    limiter: Limiter,
    clients: AiClients,
) -> AiSettingsOut:
    """A new own key, provider or model is tried on a sample email before it is saved."""
    settings = ai_service.update_ai_settings(
        db,
        ctx,
        enabled=body.enabled,
        mode=body.mode,
        reply_summaries=body.reply_summaries,
        insights=body.insights,
        monthly_summary=body.monthly_summary,
        provider=body.provider,
        model=body.model,
        api_key=body.api_key.get_secret_value() if body.api_key else None,
        make_client=clients,
        limiter=limiter,
    )
    db.commit()
    return settings


@router.post("/organizations/current/ai-settings/test", response_model=AiTestOut)
def try_ai_settings(
    body: TestAiRequest, ctx: AiManager, db: DbSession, limiter: Limiter, clients: AiClients
) -> AiTestOut:
    """Summarize a sample email with this provider, model and key, without saving them."""
    return ai_service.try_key(
        db,
        ctx,
        provider=body.provider,
        model=body.model,
        api_key=body.api_key.get_secret_value() if body.api_key else None,
        make_client=clients,
        limiter=limiter,
    )


@router.get("/organizations/current/members", response_model=list[MemberOut])
def list_members(
    ctx: Annotated[OrgContext, Depends(require(Permission.MEMBERS_VIEW))], db: DbSession
) -> list[MemberOut]:
    return [
        MemberOut(
            id=member.id,
            email=user.email,
            full_name=user.full_name,
            role=member.role,
            joined_at=member.created_at,
            is_you=user.id == ctx.user.id,
        )
        for member, user in org_service.list_members(db, ctx)
    ]


@router.post(
    "/organizations/current/invitations",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=Message,
)
def invite_member(
    body: InviteRequest,
    ctx: Annotated[OrgContext, Depends(require(Permission.MEMBERS_MANAGE))],
    db: DbSession,
    limiter: Limiter,
    mailer: Mailer,
    tasks: BackgroundTasks,
) -> Message:
    limiter.hit("invite", str(ctx.organization.id), limit=50, window_seconds=3600)
    email = org_service.invite_member(db, ctx, email=body.email, role=body.role)
    db.commit()
    tasks.add_task(send_safely, mailer, email)
    return Message(detail="Invitation sent.")


@router.get("/organizations/current/invitations", response_model=list[InvitationOut])
def list_invitations(
    ctx: Annotated[OrgContext, Depends(require(Permission.MEMBERS_MANAGE))], db: DbSession
) -> list[InvitationOut]:
    return [
        InvitationOut(
            id=i.id, email=i.email, role=i.role, invited_at=i.created_at, expires_at=i.expires_at
        )
        for i in org_service.list_invitations(db, ctx)
    ]


@router.delete(
    "/organizations/current/invitations/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT
)
def cancel_invitation(
    invitation_id: uuid.UUID,
    ctx: Annotated[OrgContext, Depends(require(Permission.MEMBERS_MANAGE))],
    db: DbSession,
) -> Response:
    org_service.cancel_invitation(db, ctx, invitation_id)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch("/organizations/current/members/{member_id}", response_model=Message)
def change_member_role(
    member_id: uuid.UUID,
    body: ChangeRoleRequest,
    ctx: Annotated[OrgContext, Depends(require(Permission.MEMBERS_MANAGE))],
    db: DbSession,
) -> Message:
    org_service.change_member_role(db, ctx, member_id, body.role)
    db.commit()
    return Message(detail="Role updated.")


@router.delete("/organizations/current/members/{member_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(member_id: uuid.UUID, ctx: CurrentOrg, db: DbSession) -> Response:
    # Permission is checked in the service: managers remove others; anyone may leave.
    org_service.remove_member(db, ctx, member_id)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/invitations/accept", response_model=InvitationAccepted)
def accept_invitation(body: TokenRequest, auth: VerifiedAuth, db: DbSession) -> InvitationAccepted:
    organization = org_service.accept_invitation(db, auth.user, body.token)
    ctx = org_service.switch_organization(db, auth.session, auth.user, organization.slug)
    db.commit()
    return InvitationAccepted(organization=_current(ctx.organization, ctx.role))


# --------------------------------------------------------------------------- owner danger zone


@router.get("/organizations/current/audit-log", response_model=Page[AuditLogEntryOut])
def list_audit_log(
    ctx: Owner, db: DbSession, page: PageNo = 1, page_size: PageSize = 50
) -> Page[AuditLogEntryOut]:
    entries, total = org_service.list_audit_log(db, ctx, page=page, page_size=page_size)
    items = [
        AuditLogEntryOut(
            id=e.id,
            action=e.action,
            actor_email=e.actor_email,
            target_type=e.target_type,
            target_id=e.target_id,
            details=e.details,
            created_at=e.created_at,
        )
        for e in entries
    ]
    return Page(items=items, total=total, page=page, page_size=page_size)


@router.post("/organizations/current/transfer-ownership", response_model=Message)
def transfer_ownership(
    body: TransferOwnershipRequest,
    ctx: Annotated[OrgContext, Depends(require(Permission.OWNERSHIP_TRANSFER))],
    db: DbSession,
) -> Message:
    org_service.transfer_ownership(db, ctx, body.member_id)
    db.commit()
    return Message(detail="Ownership transferred. You are now an admin.")
