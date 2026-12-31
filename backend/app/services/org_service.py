"""Organizations, membership, roles and invitations (plan §4).

Rules enforced here (in addition to route-level permission checks):
- Every lookup is scoped to the caller's current organization.
- Admins cannot manage owners or grant the owner role.
- An organization always keeps at least one owner (checked under row locks).
- Invitations are bound to an email address and accepted only by a verified user
  with that address.
- The owner-only "danger zone" (audit log, ownership transfer) never crosses the
  tenant boundary: every query below is still scoped to ctx.organization.id.
"""

import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import exists, func, select, update
from sqlalchemy.orm import Session

from app.core import security
from app.core.config import Settings, get_settings
from app.database.models import (
    AuditLog,
    Organization,
    OrganizationInvitation,
    OrganizationMember,
    User,
    UserSession,
)
from app.database.models.enums import MemberRole, OrganizationStatus
from app.services import billing_service
from app.services import email as emails
from app.services.audit import record_audit
from app.services.email_address import normalize_email
from app.services.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from app.services.permissions import Permission, can_manage_role, has_permission

_SLUG_CHARS = re.compile(r"[^a-z0-9]+")


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class OrgContext:
    """The authenticated user acting inside their current organization."""

    user: User
    organization: Organization
    membership: OrganizationMember

    @property
    def role(self) -> MemberRole:
        return self.membership.role

    def require(self, permission: Permission) -> None:
        if not has_permission(self.role, permission):
            raise PermissionDeniedError("You do not have permission to do this.")


# --------------------------------------------------------------------------- organizations


def validate_org_name(name: str) -> str:
    cleaned = " ".join(name.split())
    if not 2 <= len(cleaned) <= 200:
        raise ValidationError("Organization name must be 2 to 200 characters.")
    return cleaned


def unique_org_slug(db: Session, name: str) -> str:
    base = _SLUG_CHARS.sub("-", name.lower()).strip("-")[:50].strip("-") or "org"
    slug = base
    while db.scalar(select(exists().where(Organization.slug == slug))):
        slug = f"{base}-{secrets.token_hex(3)}"
    return slug


def create_organization(db: Session, *, name: str, owner: User) -> Organization:
    organization = Organization(name=validate_org_name(name), slug=unique_org_slug(db, name))
    db.add(organization)
    db.flush()
    db.add(
        OrganizationMember(organization_id=organization.id, user_id=owner.id, role=MemberRole.OWNER)
    )
    record_audit(
        db,
        action="organization.created",
        organization_id=organization.id,
        actor_user_id=owner.id,
        target_type="organization",
        target_id=organization.id,
    )
    db.flush()
    return organization


def list_user_organizations(
    db: Session, user_id: uuid.UUID
) -> list[tuple[Organization, MemberRole]]:
    rows = db.execute(
        select(Organization, OrganizationMember.role)
        .join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
        .where(OrganizationMember.user_id == user_id)
        .order_by(Organization.name)
    )
    return [(org, role) for org, role in rows]


def resolve_context(db: Session, session: UserSession, user: User) -> OrgContext:
    """Re-validate the session's current organization against live membership."""
    if session.current_organization_id is None:
        raise PermissionDeniedError("Select an organization first.")
    ctx = member_context(db, session.current_organization_id, user)
    if ctx is None:
        session.current_organization_id = None
        raise PermissionDeniedError("You no longer have access to this organization.")
    return ctx


def member_context(db: Session, organization_id: uuid.UUID, user: User) -> OrgContext | None:
    """The user acting in that organization; None if they aren't a member of it."""
    row = db.execute(
        select(Organization, OrganizationMember)
        .join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
        .where(Organization.id == organization_id, OrganizationMember.user_id == user.id)
    ).first()
    if row is None:
        return None
    organization, membership = row
    if organization.status != OrganizationStatus.ACTIVE:
        raise PermissionDeniedError("This organization is suspended.")
    return OrgContext(user, organization, membership)


def switch_organization(db: Session, session: UserSession, user: User, slug: str) -> OrgContext:
    organization = db.scalar(
        select(Organization)
        .join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
        .where(Organization.slug == slug, OrganizationMember.user_id == user.id)
    )
    if organization is None:
        raise NotFoundError("Organization not found.")
    session.current_organization_id = organization.id
    db.flush()
    return resolve_context(db, session, user)


def update_organization(db: Session, ctx: OrgContext, *, name: str) -> Organization:
    ctx.require(Permission.ORGANIZATION_UPDATE)
    old = ctx.organization.name
    ctx.organization.name = validate_org_name(name)
    record_audit(
        db,
        action="organization.updated",
        organization_id=ctx.organization.id,
        actor_user_id=ctx.user.id,
        target_type="organization",
        target_id=ctx.organization.id,
        details={"name": {"from": old, "to": ctx.organization.name}},
    )
    db.flush()
    return ctx.organization


# --------------------------------------------------------------------------- members


def list_members(db: Session, ctx: OrgContext) -> list[tuple[OrganizationMember, User]]:
    ctx.require(Permission.MEMBERS_VIEW)
    rows = db.execute(
        select(OrganizationMember, User)
        .join(User, User.id == OrganizationMember.user_id)
        .where(OrganizationMember.organization_id == ctx.organization.id)
        .order_by(User.email)
    )
    return [(member, user) for member, user in rows]


def _get_member(db: Session, ctx: OrgContext, member_id: uuid.UUID) -> OrganizationMember:
    member = db.scalar(
        select(OrganizationMember)
        .where(
            OrganizationMember.id == member_id,
            OrganizationMember.organization_id == ctx.organization.id,
        )
        .with_for_update()
    )
    if member is None:
        raise NotFoundError("Member not found.")
    return member


def ensure_another_owner(db: Session, organization_id: uuid.UUID, member_id: uuid.UUID) -> None:
    owners = db.scalars(
        select(OrganizationMember.id)
        .where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.role == MemberRole.OWNER,
        )
        .with_for_update()
    ).all()
    if not [owner for owner in owners if owner != member_id]:
        raise ConflictError("An organization must keep at least one owner.")


def change_member_role(
    db: Session, ctx: OrgContext, member_id: uuid.UUID, new_role: MemberRole
) -> OrganizationMember:
    ctx.require(Permission.MEMBERS_MANAGE)
    member = _get_member(db, ctx, member_id)
    if not (can_manage_role(ctx.role, member.role) and can_manage_role(ctx.role, new_role)):
        raise PermissionDeniedError("Only owners can manage owners.")
    if member.role == new_role:
        return member
    if member.role == MemberRole.OWNER:
        ensure_another_owner(db, ctx.organization.id, member.id)
    old = member.role
    member.role = new_role
    record_audit(
        db,
        action="member.role_changed",
        organization_id=ctx.organization.id,
        actor_user_id=ctx.user.id,
        target_type="organization_member",
        target_id=member.id,
        details={"from": old.value, "to": new_role.value},
    )
    db.flush()
    return member


def remove_member(db: Session, ctx: OrgContext, member_id: uuid.UUID) -> None:
    """Remove a member. Any member may remove themselves (leave the organization)."""
    member = _get_member(db, ctx, member_id)
    leaving = member.user_id == ctx.user.id
    if not leaving:
        ctx.require(Permission.MEMBERS_MANAGE)
        if not can_manage_role(ctx.role, member.role):
            raise PermissionDeniedError("Only owners can manage owners.")
    if member.role == MemberRole.OWNER:
        ensure_another_owner(db, ctx.organization.id, member.id)

    db.delete(member)
    # Sessions pointing at this organization lose it immediately.
    db.execute(
        update(UserSession)
        .where(
            UserSession.user_id == member.user_id,
            UserSession.current_organization_id == ctx.organization.id,
        )
        .values(current_organization_id=None)
    )
    record_audit(
        db,
        action="member.left" if leaving else "member.removed",
        organization_id=ctx.organization.id,
        actor_user_id=ctx.user.id,
        target_type="user",
        target_id=member.user_id,
    )
    db.flush()


# --------------------------------------------------------------------------- invitations


def invite_member(
    db: Session,
    ctx: OrgContext,
    *,
    email: str,
    role: MemberRole,
    settings: Settings | None = None,
) -> emails.OutgoingEmail:
    settings = settings or get_settings()
    ctx.require(Permission.MEMBERS_MANAGE)
    if not can_manage_role(ctx.role, role):
        raise PermissionDeniedError("Only owners can invite owners.")
    billing_service.enforce_member_limit(db, ctx.organization.id)
    email = normalize_email(email)

    already_member = db.scalar(
        select(
            exists()
            .where(User.email == email)
            .where(OrganizationMember.user_id == User.id)
            .where(OrganizationMember.organization_id == ctx.organization.id)
        )
    )
    if already_member:
        raise ConflictError("This person is already a member.")

    now = _now()
    db.execute(  # replace any open invitation for the same address
        update(OrganizationInvitation)
        .where(
            OrganizationInvitation.organization_id == ctx.organization.id,
            OrganizationInvitation.email == email,
            OrganizationInvitation.accepted_at.is_(None),
            OrganizationInvitation.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    raw = security.new_token()
    invitation = OrganizationInvitation(
        organization_id=ctx.organization.id,
        email=email,
        role=role,
        token_hash=security.hash_token(raw),
        invited_by_user_id=ctx.user.id,
        expires_at=now + timedelta(days=settings.invitation_ttl_days),
    )
    db.add(invitation)
    db.flush()
    record_audit(
        db,
        action="member.invited",
        organization_id=ctx.organization.id,
        actor_user_id=ctx.user.id,
        target_type="organization_invitation",
        target_id=invitation.id,
        details={"email": email, "role": role.value},
    )
    return emails.invitation_email(email, ctx.organization.name, role.value, raw)


def list_invitations(db: Session, ctx: OrgContext) -> list[OrganizationInvitation]:
    """Invitations still waiting to be accepted: not accepted, cancelled or expired."""
    ctx.require(Permission.MEMBERS_MANAGE)
    return list(
        db.scalars(
            select(OrganizationInvitation)
            .where(
                OrganizationInvitation.organization_id == ctx.organization.id,
                OrganizationInvitation.accepted_at.is_(None),
                OrganizationInvitation.revoked_at.is_(None),
                OrganizationInvitation.expires_at > _now(),
            )
            .order_by(OrganizationInvitation.created_at.desc())
        )
    )


def cancel_invitation(db: Session, ctx: OrgContext, invitation_id: uuid.UUID) -> None:
    """Cancel an open invitation; its link stops working."""
    ctx.require(Permission.MEMBERS_MANAGE)
    invitation = db.scalar(
        select(OrganizationInvitation)
        .where(
            OrganizationInvitation.id == invitation_id,
            OrganizationInvitation.organization_id == ctx.organization.id,
            OrganizationInvitation.accepted_at.is_(None),
            OrganizationInvitation.revoked_at.is_(None),
        )
        .with_for_update()
    )
    if invitation is None:
        raise NotFoundError("Invitation not found.")
    if not can_manage_role(ctx.role, invitation.role):
        raise PermissionDeniedError("Only owners can manage owners.")
    invitation.revoked_at = _now()
    record_audit(
        db,
        action="member.invitation_cancelled",
        organization_id=ctx.organization.id,
        actor_user_id=ctx.user.id,
        target_type="organization_invitation",
        target_id=invitation.id,
        details={"email": invitation.email, "role": invitation.role.value},
    )
    db.flush()


def accept_invitation(db: Session, user: User, token: str) -> Organization:
    invitation = db.scalar(
        select(OrganizationInvitation)
        .where(OrganizationInvitation.token_hash == security.hash_token(token))
        .with_for_update()
    )
    now = _now()
    if (
        invitation is None
        or invitation.accepted_at is not None
        or invitation.revoked_at is not None
        or invitation.expires_at <= now
    ):
        raise ValidationError("This invitation is invalid or has expired.")
    if invitation.email != user.email:
        raise PermissionDeniedError("This invitation was sent to a different email address.")
    if user.email_verified_at is None:
        raise PermissionDeniedError("Verify your email address first.")

    organization = db.get(Organization, invitation.organization_id)
    if organization is None or organization.status != OrganizationStatus.ACTIVE:
        raise ValidationError("This invitation is invalid or has expired.")

    is_member = db.scalar(
        select(
            exists().where(
                OrganizationMember.organization_id == organization.id,
                OrganizationMember.user_id == user.id,
            )
        )
    )
    if not is_member:
        db.add(
            OrganizationMember(
                organization_id=organization.id, user_id=user.id, role=invitation.role
            )
        )
    invitation.accepted_at = now
    record_audit(
        db,
        action="member.joined",
        organization_id=organization.id,
        actor_user_id=user.id,
        target_type="organization_invitation",
        target_id=invitation.id,
        details={"role": invitation.role.value},
    )
    db.flush()
    return organization


# --------------------------------------------------------------------------- owner danger zone

AUDIT_LOG_MAX_PAGE_SIZE = 100


def _audit_page_args(page: int, page_size: int) -> tuple[int, int]:
    if page < 1 or not 1 <= page_size <= AUDIT_LOG_MAX_PAGE_SIZE:
        raise ValidationError(f"page must be >= 1 and page_size 1-{AUDIT_LOG_MAX_PAGE_SIZE}.")
    return page_size, (page - 1) * page_size


@dataclass(frozen=True)
class AuditLogEntry:
    id: uuid.UUID
    action: str
    actor_email: str | None
    target_type: str | None
    target_id: uuid.UUID | None
    details: dict[str, Any] | None
    created_at: datetime


def list_audit_log(
    db: Session, ctx: OrgContext, *, page: int, page_size: int
) -> tuple[list[AuditLogEntry], int]:
    """Owner-only: every recorded security-relevant action for this organization."""
    ctx.require(Permission.AUDIT_LOG_VIEW)
    limit, offset = _audit_page_args(page, page_size)
    total = (
        db.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(AuditLog.organization_id == ctx.organization.id)
        )
        or 0
    )
    rows = db.execute(
        select(AuditLog, User.email)
        .outerjoin(User, User.id == AuditLog.actor_user_id)
        .where(AuditLog.organization_id == ctx.organization.id)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    entries = [
        AuditLogEntry(
            id=log.id,
            action=log.action,
            actor_email=email,
            target_type=log.target_type,
            target_id=log.target_id,
            details=log.details,
            created_at=log.created_at,
        )
        for log, email in rows
    ]
    return entries, total


def transfer_ownership(db: Session, ctx: OrgContext, member_id: uuid.UUID) -> OrganizationMember:
    """Owner-only convenience: promote another member to owner and step down to admin,
    atomically. Equivalent to two change_member_role calls, but never passes through a
    state with zero owners and is one audit entry instead of two."""
    ctx.require(Permission.OWNERSHIP_TRANSFER)
    if member_id == ctx.membership.id:
        raise ValidationError("You are already the owner.")
    member = _get_member(db, ctx, member_id)
    if member.role == MemberRole.OWNER:
        raise ConflictError("This member is already an owner.")

    previous_owner_user_id = ctx.user.id
    member.role = MemberRole.OWNER
    ctx.membership.role = MemberRole.ADMIN
    record_audit(
        db,
        action="organization.ownership_transferred",
        organization_id=ctx.organization.id,
        actor_user_id=ctx.user.id,
        target_type="user",
        target_id=member.user_id,
        details={
            "previous_owner_user_id": str(previous_owner_user_id),
            "new_owner_user_id": str(member.user_id),
        },
    )
    db.flush()
    return member
