"""Platform admin endpoints. Every route here requires PlatformAdmin (see
app/api/deps.py) and is deliberately NOT scoped to the caller's current organization —
it can see and act on every organization and user. There is no HTTP path that grants
this access; see app/cli.py.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from app.api.deps import DbSession, PlatformAdmin
from app.schemas.analytics import Page
from app.schemas.auth import Message
from app.schemas.platform import (
    CreateOrganizationForUserRequest,
    PlatformOrganizationDetailOut,
    PlatformOrganizationOut,
    PlatformOrgMemberOut,
    PlatformUserDetailOut,
    PlatformUserOrgOut,
    PlatformUserOut,
)
from app.services import platform_admin_service as platform

router = APIRouter(prefix="/platform", tags=["platform-admin"])

PageNo = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=platform.PLATFORM_MAX_PAGE_SIZE)]


# --------------------------------------------------------------------------- organizations


@router.get("/organizations", response_model=Page[PlatformOrganizationOut])
def list_organizations(
    admin: PlatformAdmin,
    db: DbSession,
    search: str | None = None,
    page: PageNo = 1,
    page_size: PageSize = 25,
) -> Page[PlatformOrganizationOut]:
    items, total = platform.list_organizations(db, search=search, page=page, page_size=page_size)
    return Page(
        items=[PlatformOrganizationOut(**vars(i)) for i in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/organizations", status_code=status.HTTP_201_CREATED, response_model=PlatformOrganizationOut
)
def create_organization(
    body: CreateOrganizationForUserRequest, admin: PlatformAdmin, db: DbSession
) -> PlatformOrganizationOut:
    org, owner_email = platform.create_organization_for_user(
        db, name=body.name, owner_email=body.owner_email, actor=admin
    )
    db.commit()
    return PlatformOrganizationOut(
        id=org.id,
        slug=org.slug,
        name=org.name,
        status=org.status,
        created_at=org.created_at,
        member_count=1,
        domain_count=0,
        owner_email=owner_email,
    )


@router.get("/organizations/{organization_id}", response_model=PlatformOrganizationDetailOut)
def get_organization(
    organization_id: uuid.UUID, admin: PlatformAdmin, db: DbSession
) -> PlatformOrganizationDetailOut:
    detail = platform.get_organization(db, organization_id)
    return PlatformOrganizationDetailOut(
        id=detail.id,
        slug=detail.slug,
        name=detail.name,
        status=detail.status,
        created_at=detail.created_at,
        domain_count=detail.domain_count,
        members=[PlatformOrgMemberOut(**vars(m)) for m in detail.members],
        domain_names=detail.domain_names,
    )


@router.post("/organizations/{organization_id}/suspend", response_model=Message)
def suspend_organization(
    organization_id: uuid.UUID, admin: PlatformAdmin, db: DbSession
) -> Message:
    platform.suspend_organization(db, organization_id, admin)
    db.commit()
    return Message(detail="Organization suspended.")


@router.post("/organizations/{organization_id}/reactivate", response_model=Message)
def reactivate_organization(
    organization_id: uuid.UUID, admin: PlatformAdmin, db: DbSession
) -> Message:
    platform.reactivate_organization(db, organization_id, admin)
    db.commit()
    return Message(detail="Organization reactivated.")


@router.delete("/organizations/{organization_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_organization(
    organization_id: uuid.UUID, admin: PlatformAdmin, db: DbSession
) -> Response:
    platform.delete_organization(db, organization_id, admin)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------------------------------- users


@router.get("/users", response_model=Page[PlatformUserOut])
def list_users(
    admin: PlatformAdmin,
    db: DbSession,
    search: str | None = None,
    page: PageNo = 1,
    page_size: PageSize = 25,
) -> Page[PlatformUserOut]:
    items, total = platform.list_users(db, search=search, page=page, page_size=page_size)
    return Page(
        items=[PlatformUserOut(**vars(i)) for i in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/users/{user_id}", response_model=PlatformUserDetailOut)
def get_user(user_id: uuid.UUID, admin: PlatformAdmin, db: DbSession) -> PlatformUserDetailOut:
    detail = platform.get_user(db, user_id)
    return PlatformUserDetailOut(
        id=detail.id,
        email=detail.email,
        full_name=detail.full_name,
        is_active=detail.is_active,
        is_platform_admin=detail.is_platform_admin,
        email_verified=detail.email_verified,
        created_at=detail.created_at,
        organizations=[PlatformUserOrgOut(**vars(o)) for o in detail.organizations],
    )


@router.post("/users/{user_id}/suspend", response_model=Message)
def suspend_user(user_id: uuid.UUID, admin: PlatformAdmin, db: DbSession) -> Message:
    platform.suspend_user(db, user_id, admin)
    db.commit()
    return Message(detail="User suspended.")


@router.post("/users/{user_id}/reactivate", response_model=Message)
def reactivate_user(user_id: uuid.UUID, admin: PlatformAdmin, db: DbSession) -> Message:
    platform.reactivate_user(db, user_id, admin)
    db.commit()
    return Message(detail="User reactivated.")


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user(user_id: uuid.UUID, admin: PlatformAdmin, db: DbSession) -> Response:
    platform.delete_user(db, user_id, admin)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
