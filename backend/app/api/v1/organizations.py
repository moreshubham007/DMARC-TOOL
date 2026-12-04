"""Organization, membership and invitation endpoints (plan §9)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Response, status

from app.api.deps import CurrentOrg, DbSession, VerifiedAuth, require
from app.core.rate_limit import RateLimiter, get_rate_limiter
from app.database.models import Organization
from app.database.models.enums import MemberRole
from app.schemas.auth import Message, OrganizationSummary, TokenRequest
from app.schemas.organizations import (
    ChangeRoleRequest,
    CurrentOrganization,
    InvitationAccepted,
    InviteRequest,
    MemberOut,
    SwitchOrganizationRequest,
    UpdateOrganizationRequest,
)
from app.services import org_service
from app.services.email import EmailSender, get_email_sender, send_safely
from app.services.org_service import OrgContext
from app.services.permissions import Permission

router = APIRouter(tags=["organizations"])

Limiter = Annotated[RateLimiter, Depends(get_rate_limiter)]
Mailer = Annotated[EmailSender, Depends(get_email_sender)]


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
