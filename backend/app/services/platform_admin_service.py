"""Platform-wide operator actions, deliberately crossing the tenant boundary.

Everything here is reached only through app.api.deps.PlatformAdmin (requires
User.is_platform_admin, which no HTTP endpoint can set — see app/cli.py). Nothing in
this module is scoped by organization_id the way every other service in the app is;
that is the entire point of it, so treat changes here with extra care.

Deletion rules (plan §5.3: no cascading deletion of historical data without an
explicit retention workflow):
- An organization can only be hard-deleted once it has zero domains — meaning none
  were ever added, not merely that they are all disabled: disabling a domain keeps
  its row (and its history) by design (plan §5.3), so it never lowers this count.
  Because every tenant-owned table is reachable only through a domain (directly or
  through a reporting endpoint), zero domains transitively means zero reports,
  records, attachments and ingestion history for that tenant — there is nothing to
  lose. An organization that ever had a domain can only be suspended.
- A user can only be hard-deleted once none of their organizations would be left
  without an owner.
- Deleting either preserves the audit log: audit_logs.organization_id/actor_user_id
  are ON DELETE SET NULL (see models/audit.py), never RESTRICT, so the historical
  record of what happened survives even when who/where it happened to is gone.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from app.core.security import hash_password, new_token
from app.database.models import (
    AiExplanation,
    AiSettings,
    AiUsage,
    Domain,
    InboxAccount,
    Organization,
    OrganizationInvitation,
    OrganizationMember,
    Payment,
    User,
    UserSession,
)
from app.database.models.enums import MemberRole, OrganizationStatus, UserTokenPurpose
from app.services import billing_service
from app.services import email as emails
from app.services.audit import record_audit
from app.services.auth_service import issue_user_token
from app.services.email_address import normalize_email
from app.services.errors import ConflictError, NotFoundError, ValidationError
from app.services.org_service import ensure_another_owner, unique_org_slug, validate_org_name

PLATFORM_MAX_PAGE_SIZE = 100


def _page_args(page: int, page_size: int) -> tuple[int, int]:
    if page < 1 or not 1 <= page_size <= PLATFORM_MAX_PAGE_SIZE:
        raise ValidationError(f"page must be >= 1 and page_size 1-{PLATFORM_MAX_PAGE_SIZE}.")
    return page_size, (page - 1) * page_size


# --------------------------------------------------------------------------- organizations


@dataclass(frozen=True)
class PlatformOrganizationSummary:
    id: uuid.UUID
    slug: str
    name: str
    status: OrganizationStatus
    created_at: datetime
    member_count: int
    domain_count: int
    owner_email: str | None


def list_organizations(
    db: Session, *, search: str | None, page: int, page_size: int
) -> tuple[list[PlatformOrganizationSummary], int]:
    limit, offset = _page_args(page, page_size)
    filters = []
    if search:
        like = f"%{search.strip()}%"
        filters.append(or_(Organization.name.ilike(like), Organization.slug.ilike(like)))

    total = db.scalar(select(func.count()).select_from(Organization).where(*filters)) or 0
    orgs = db.scalars(
        select(Organization)
        .where(*filters)
        .order_by(Organization.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    if not orgs:
        return [], total

    org_ids = [o.id for o in orgs]
    member_counts = dict(
        db.execute(
            select(OrganizationMember.organization_id, func.count())
            .where(OrganizationMember.organization_id.in_(org_ids))
            .group_by(OrganizationMember.organization_id)
        ).all()
    )
    domain_counts = dict(
        db.execute(
            select(Domain.organization_id, func.count())
            .where(Domain.organization_id.in_(org_ids))
            .group_by(Domain.organization_id)
        ).all()
    )
    owners = dict(
        db.execute(
            select(OrganizationMember.organization_id, User.email)
            .join(User, User.id == OrganizationMember.user_id)
            .where(
                OrganizationMember.organization_id.in_(org_ids),
                OrganizationMember.role == MemberRole.OWNER,
            )
            .order_by(OrganizationMember.created_at)
        ).all()
    )

    items = [
        PlatformOrganizationSummary(
            id=org.id,
            slug=org.slug,
            name=org.name,
            status=org.status,
            created_at=org.created_at,
            member_count=member_counts.get(org.id, 0),
            domain_count=domain_counts.get(org.id, 0),
            owner_email=owners.get(org.id),
        )
        for org in orgs
    ]
    return items, total


@dataclass(frozen=True)
class PlatformOrgMember:
    id: uuid.UUID
    email: str
    full_name: str | None
    role: MemberRole


@dataclass(frozen=True)
class PlatformOrganizationDetail:
    id: uuid.UUID
    slug: str
    name: str
    status: OrganizationStatus
    created_at: datetime
    domain_count: int
    members: list[PlatformOrgMember]
    domain_names: list[str]


def _get_organization(db: Session, organization_id: uuid.UUID) -> Organization:
    org = db.get(Organization, organization_id)
    if org is None:
        raise NotFoundError("Organization not found.")
    return org


def get_organization(db: Session, organization_id: uuid.UUID) -> PlatformOrganizationDetail:
    org = _get_organization(db, organization_id)
    members = db.execute(
        select(OrganizationMember, User)
        .join(User, User.id == OrganizationMember.user_id)
        .where(OrganizationMember.organization_id == org.id)
        .order_by(OrganizationMember.role, User.email)
    ).all()
    domain_names = list(
        db.scalars(
            select(Domain.domain_name)
            .where(Domain.organization_id == org.id)
            .order_by(Domain.domain_name)
        )
    )
    return PlatformOrganizationDetail(
        id=org.id,
        slug=org.slug,
        name=org.name,
        status=org.status,
        created_at=org.created_at,
        domain_count=len(domain_names),
        members=[
            PlatformOrgMember(id=m.id, email=u.email, full_name=u.full_name, role=m.role)
            for m, u in members
        ],
        domain_names=domain_names,
    )


def create_organization_for_user(
    db: Session, *, name: str, owner_email: str, actor: User
) -> tuple[Organization, str]:
    """Platform-initiated onboarding: create an organization owned by an existing user.
    The owner may still be unverified (e.g. just created by `create_user`); they cannot
    use the app until they verify. Returns (organization, normalized_owner_email)."""
    email = normalize_email(owner_email)
    owner = db.scalar(select(User).where(User.email == email))
    if owner is None:
        raise NotFoundError("No user with that email address exists yet.")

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
    record_audit(
        db,
        action="platform.organization_created",
        organization_id=organization.id,
        actor_user_id=actor.id,
        target_type="organization",
        target_id=organization.id,
        details={"owner_email": email},
    )
    db.flush()
    return organization, email


def add_member(
    db: Session, organization_id: uuid.UUID, *, email: str, role: MemberRole, actor: User
) -> PlatformOrgMember:
    """Add an existing user to an organization directly (no invitation)."""
    org = _get_organization(db, organization_id)
    normalized = normalize_email(email)
    user = db.scalar(select(User).where(User.email == normalized))
    if user is None:
        raise NotFoundError("No user with that email address exists yet.")
    existing = db.scalar(
        select(OrganizationMember.id).where(
            OrganizationMember.organization_id == org.id, OrganizationMember.user_id == user.id
        )
    )
    if existing is not None:
        raise ConflictError(f"{normalized} is already a member of {org.name}.")
    billing_service.enforce_member_limit(db, org.id)
    member = OrganizationMember(organization_id=org.id, user_id=user.id, role=role)
    db.add(member)
    db.flush()
    record_audit(
        db,
        action="platform.member_added",
        organization_id=org.id,
        actor_user_id=actor.id,
        target_type="user",
        target_id=user.id,
        details={"email": normalized, "role": role.value},
    )
    db.flush()
    return PlatformOrgMember(id=member.id, email=user.email, full_name=user.full_name, role=role)


def remove_member(
    db: Session, organization_id: uuid.UUID, member_id: uuid.UUID, actor: User
) -> None:
    """Remove a user from an organization. The last owner cannot be removed."""
    member = db.scalar(
        select(OrganizationMember).where(
            OrganizationMember.id == member_id,
            OrganizationMember.organization_id == organization_id,
        )
    )
    if member is None:
        raise NotFoundError("Member not found.")
    if member.role == MemberRole.OWNER:
        ensure_another_owner(db, organization_id, member.id)
    db.delete(member)
    # Sessions pointing at this organization lose it immediately.
    db.execute(
        update(UserSession)
        .where(
            UserSession.user_id == member.user_id,
            UserSession.current_organization_id == organization_id,
        )
        .values(current_organization_id=None)
    )
    record_audit(
        db,
        action="platform.member_removed",
        organization_id=organization_id,
        actor_user_id=actor.id,
        target_type="user",
        target_id=member.user_id,
    )
    db.flush()


def suspend_organization(db: Session, organization_id: uuid.UUID, actor: User) -> Organization:
    org = _get_organization(db, organization_id)
    if org.status != OrganizationStatus.SUSPENDED:
        org.status = OrganizationStatus.SUSPENDED
        record_audit(
            db,
            action="platform.organization_suspended",
            organization_id=org.id,
            actor_user_id=actor.id,
            target_type="organization",
            target_id=org.id,
        )
        db.flush()
    return org


def reactivate_organization(db: Session, organization_id: uuid.UUID, actor: User) -> Organization:
    org = _get_organization(db, organization_id)
    if org.status != OrganizationStatus.ACTIVE:
        org.status = OrganizationStatus.ACTIVE
        record_audit(
            db,
            action="platform.organization_reactivated",
            organization_id=org.id,
            actor_user_id=actor.id,
            target_type="organization",
            target_id=org.id,
        )
        db.flush()
    return org


def delete_organization(db: Session, organization_id: uuid.UUID, actor: User) -> None:
    org = _get_organization(db, organization_id)
    domain_count = (
        db.scalar(select(func.count()).select_from(Domain).where(Domain.organization_id == org.id))
        or 0
    )
    if domain_count > 0:
        # Disabling a domain keeps its row (and its history) on purpose (plan §5.3), so
        # it never lowers this count - there is no action that unblocks deletion here.
        raise ConflictError(
            "This organization has added domains and may have historical reports "
            "attached to them. It can only be suspended, not deleted."
        )
    if db.scalar(select(Payment.id).where(Payment.organization_id == org.id).limit(1)):
        raise ConflictError(
            "This organization has payment history, which must be kept. "
            "It can only be suspended, not deleted."
        )

    record_audit(
        db,
        action="platform.organization_deleted",
        organization_id=org.id,
        actor_user_id=actor.id,
        target_type="organization",
        target_id=org.id,
        details={"slug": org.slug, "name": org.name},
    )
    db.execute(
        delete(OrganizationInvitation).where(OrganizationInvitation.organization_id == org.id)
    )
    # Connected mailboxes hold only a copy of the customer's mail; their folders, messages
    # and access grants go with them (ON DELETE CASCADE).
    db.execute(delete(InboxAccount).where(InboxAccount.organization_id == org.id))
    db.execute(delete(AiSettings).where(AiSettings.organization_id == org.id))
    db.execute(delete(AiUsage).where(AiUsage.organization_id == org.id))
    db.execute(delete(AiExplanation).where(AiExplanation.organization_id == org.id))
    db.execute(delete(OrganizationMember).where(OrganizationMember.organization_id == org.id))
    db.delete(org)
    db.flush()


# --------------------------------------------------------------------------- users


@dataclass(frozen=True)
class PlatformUserSummary:
    id: uuid.UUID
    email: str
    full_name: str | None
    is_active: bool
    is_platform_admin: bool
    email_verified: bool
    created_at: datetime
    organization_count: int


def list_users(
    db: Session, *, search: str | None, page: int, page_size: int
) -> tuple[list[PlatformUserSummary], int]:
    limit, offset = _page_args(page, page_size)
    filters = []
    if search:
        like = f"%{search.strip()}%"
        filters.append(or_(User.email.ilike(like), User.full_name.ilike(like)))

    total = db.scalar(select(func.count()).select_from(User).where(*filters)) or 0
    users = db.scalars(
        select(User).where(*filters).order_by(User.created_at.desc()).limit(limit).offset(offset)
    ).all()
    if not users:
        return [], total

    user_ids = [u.id for u in users]
    org_counts = dict(
        db.execute(
            select(OrganizationMember.user_id, func.count())
            .where(OrganizationMember.user_id.in_(user_ids))
            .group_by(OrganizationMember.user_id)
        ).all()
    )
    items = [
        PlatformUserSummary(
            id=u.id,
            email=u.email,
            full_name=u.full_name,
            is_active=u.is_active,
            is_platform_admin=u.is_platform_admin,
            email_verified=u.email_verified_at is not None,
            created_at=u.created_at,
            organization_count=org_counts.get(u.id, 0),
        )
        for u in users
    ]
    return items, total


@dataclass(frozen=True)
class PlatformUserOrg:
    slug: str
    name: str
    role: MemberRole


@dataclass(frozen=True)
class PlatformUserDetail:
    id: uuid.UUID
    email: str
    full_name: str | None
    is_active: bool
    is_platform_admin: bool
    email_verified: bool
    created_at: datetime
    organizations: list[PlatformUserOrg]


def _get_user(db: Session, user_id: uuid.UUID) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise NotFoundError("User not found.")
    return user


def get_user(db: Session, user_id: uuid.UUID) -> PlatformUserDetail:
    user = _get_user(db, user_id)
    rows = db.execute(
        select(Organization.slug, Organization.name, OrganizationMember.role)
        .join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
        .where(OrganizationMember.user_id == user.id)
        .order_by(Organization.name)
    ).all()
    return PlatformUserDetail(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        is_active=user.is_active,
        is_platform_admin=user.is_platform_admin,
        email_verified=user.email_verified_at is not None,
        created_at=user.created_at,
        organizations=[PlatformUserOrg(slug=s, name=n, role=r) for s, n, r in rows],
    )


ACCOUNT_SETUP_LINK_DAYS = 7


def create_user(
    db: Session, *, email: str, full_name: str | None, actor: User
) -> tuple[User, emails.OutgoingEmail]:
    """Create an account for someone else. The admin never sets or sees a password: the
    account starts with an unusable random one, and the person chooses theirs through
    a set-password link sent to the address (which also verifies it)."""
    normalized = normalize_email(email)
    if db.scalar(select(User.id).where(User.email == normalized)) is not None:
        raise ConflictError(f"A user with {normalized} already exists.")
    user = User(
        email=normalized,
        password_hash=hash_password(new_token()),
        full_name=(full_name or "").strip()[:200] or None,
    )
    db.add(user)
    db.flush()
    token = issue_user_token(
        db, user, UserTokenPurpose.PASSWORD_RESET, timedelta(days=ACCOUNT_SETUP_LINK_DAYS)
    )
    record_audit(
        db,
        action="platform.user_created",
        organization_id=None,
        actor_user_id=actor.id,
        target_type="user",
        target_id=user.id,
        details={"email": normalized},
    )
    return user, emails.account_created_email(normalized, token, ACCOUNT_SETUP_LINK_DAYS)


def _guard_not_self(actor: User, user_id: uuid.UUID, action: str) -> None:
    if user_id == actor.id:
        raise ValidationError(f"You cannot {action} your own account from here.")


def suspend_user(db: Session, user_id: uuid.UUID, actor: User) -> User:
    _guard_not_self(actor, user_id, "suspend")
    user = _get_user(db, user_id)
    if user.is_active:
        user.is_active = False  # authenticate_session checks is_active on every request
        record_audit(
            db,
            action="platform.user_suspended",
            organization_id=None,
            actor_user_id=actor.id,
            target_type="user",
            target_id=user.id,
        )
        db.flush()
    return user


def reactivate_user(db: Session, user_id: uuid.UUID, actor: User) -> User:
    user = _get_user(db, user_id)
    if not user.is_active:
        user.is_active = True
        record_audit(
            db,
            action="platform.user_reactivated",
            organization_id=None,
            actor_user_id=actor.id,
            target_type="user",
            target_id=user.id,
        )
        db.flush()
    return user


def delete_user(db: Session, user_id: uuid.UUID, actor: User) -> None:
    _guard_not_self(actor, user_id, "delete")
    user = _get_user(db, user_id)

    memberships = db.execute(
        select(OrganizationMember, Organization.name)
        .join(Organization, Organization.id == OrganizationMember.organization_id)
        .where(OrganizationMember.user_id == user.id)
    ).all()
    for membership, org_name in memberships:
        if membership.role != MemberRole.OWNER:
            continue
        other_owners = (
            db.scalar(
                select(func.count())
                .select_from(OrganizationMember)
                .where(
                    OrganizationMember.organization_id == membership.organization_id,
                    OrganizationMember.role == MemberRole.OWNER,
                    OrganizationMember.id != membership.id,
                )
            )
            or 0
        )
        if other_owners == 0:
            raise ConflictError(
                f"{user.email} is the sole owner of '{org_name}'. Transfer ownership "
                "there first, or delete that organization."
            )

    record_audit(
        db,
        action="platform.user_deleted",
        organization_id=None,
        actor_user_id=actor.id,
        target_type="user",
        target_id=user.id,
        details={"email": user.email},
    )
    db.execute(delete(OrganizationMember).where(OrganizationMember.user_id == user.id))
    db.delete(user)  # sessions and tokens cascade; audit_logs.actor_user_id is set null
    db.flush()
