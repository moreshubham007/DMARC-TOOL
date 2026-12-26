"""Platform admin endpoints. Every route here requires PlatformAdmin (see
app/api/deps.py) and is deliberately NOT scoped to the caller's current organization —
it can see and act on every organization and user. There is no HTTP path that grants
this access; see app/cli.py.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Response, status

from app.api.deps import DbSession, PlatformAdmin
from app.api.v1.inbox import SignInProvider
from app.api.v1.organizations import AiClients, Limiter
from app.database.models.enums import InboxProvider
from app.inbox import oauth
from app.schemas.ai import AiTestOut, PlatformAiOut, TestAiRequest, UpdatePlatformAiRequest
from app.schemas.analytics import Page
from app.schemas.auth import Message
from app.schemas.platform import (
    AddMemberRequest,
    CreateOrganizationForUserRequest,
    CreateUserRequest,
    PlatformOrganizationDetailOut,
    PlatformOrganizationOut,
    PlatformOrgMemberOut,
    PlatformSignInOut,
    PlatformUserDetailOut,
    PlatformUserOrgOut,
    PlatformUserOut,
    ReportingAddressOut,
    SetReportingAddressRequest,
    SetSignInClientRequest,
)
from app.services import ai_service, reporting_addresses, sign_in_clients
from app.services import platform_admin_service as platform
from app.services.email import EmailSender, get_email_sender, send_safely

router = APIRouter(prefix="/platform", tags=["platform-admin"])

PageNo = Annotated[int, Query(ge=1)]
Mailer = Annotated[EmailSender, Depends(get_email_sender)]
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


@router.post(
    "/organizations/{organization_id}/members",
    status_code=status.HTTP_201_CREATED,
    response_model=PlatformOrgMemberOut,
)
def add_member(
    organization_id: uuid.UUID, body: AddMemberRequest, admin: PlatformAdmin, db: DbSession
) -> PlatformOrgMemberOut:
    member = platform.add_member(db, organization_id, email=body.email, role=body.role, actor=admin)
    db.commit()
    return PlatformOrgMemberOut(**vars(member))


@router.delete(
    "/organizations/{organization_id}/members/{member_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def remove_member(
    organization_id: uuid.UUID, member_id: uuid.UUID, admin: PlatformAdmin, db: DbSession
) -> Response:
    platform.remove_member(db, organization_id, member_id, admin)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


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


@router.post("/users", status_code=status.HTTP_201_CREATED, response_model=PlatformUserOut)
def create_user(
    body: CreateUserRequest,
    admin: PlatformAdmin,
    db: DbSession,
    mailer: Mailer,
    tasks: BackgroundTasks,
) -> PlatformUserOut:
    user, email = platform.create_user(db, email=body.email, full_name=body.full_name, actor=admin)
    db.commit()
    tasks.add_task(send_safely, mailer, email)
    return PlatformUserOut(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        is_active=user.is_active,
        is_platform_admin=user.is_platform_admin,
        email_verified=False,
        created_at=user.created_at,
        organization_count=0,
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


# --------------------------------------------------------------------------- reporting address


def _reporting_address_out(db: DbSession) -> ReportingAddressOut:
    current, *previous = reporting_addresses.accepted(db)
    return ReportingAddressOut(current=current, previous=previous)


@router.get("/reporting-address", response_model=ReportingAddressOut)
def get_reporting_address(admin: PlatformAdmin, db: DbSession) -> ReportingAddressOut:
    return _reporting_address_out(db)


@router.put("/reporting-address", response_model=ReportingAddressOut)
def set_reporting_address(
    body: SetReportingAddressRequest, admin: PlatformAdmin, db: DbSession
) -> ReportingAddressOut:
    reporting_addresses.set_current(db, body.address, actor=admin)
    db.commit()
    return _reporting_address_out(db)


# --------------------------------------------------------------------------- Inbox Fairy AI


@router.get("/ai", response_model=PlatformAiOut)
def get_platform_ai(admin: PlatformAdmin, db: DbSession) -> PlatformAiOut:
    return ai_service.get_platform_ai(db)


@router.put("/ai", response_model=PlatformAiOut)
def set_platform_ai(
    body: UpdatePlatformAiRequest,
    admin: PlatformAdmin,
    db: DbSession,
    limiter: Limiter,
    clients: AiClients,
) -> PlatformAiOut:
    """A new key, provider or model is tried on a sample email before it is saved."""
    settings = ai_service.update_platform_ai(
        db,
        provider=body.provider,
        model=body.model,
        api_key=body.api_key.get_secret_value() if body.api_key else None,
        actor=admin,
        make_client=clients,
        limiter=limiter,
    )
    db.commit()
    return settings


@router.post("/ai/test", response_model=AiTestOut)
def try_platform_ai(
    body: TestAiRequest,
    admin: PlatformAdmin,
    db: DbSession,
    limiter: Limiter,
    clients: AiClients,
) -> AiTestOut:
    """Summarize a sample email with this provider, model and key, without saving them."""
    return ai_service.try_platform_key(
        db,
        provider=body.provider,
        model=body.model,
        api_key=body.api_key.get_secret_value() if body.api_key else None,
        make_client=clients,
        limiter=limiter,
    )


@router.delete("/ai", response_model=PlatformAiOut)
def remove_platform_ai(admin: PlatformAdmin, db: DbSession) -> PlatformAiOut:
    """Back to AI_PLATFORM_* from the environment."""
    settings = ai_service.remove_platform_ai(db, actor=admin)
    db.commit()
    return settings


# --------------------------------------------------------------------------- mailbox sign-in


@router.get("/sign-in/{provider}", response_model=PlatformSignInOut)
def get_sign_in(provider: SignInProvider, admin: PlatformAdmin, db: DbSession) -> PlatformSignInOut:
    return sign_in_clients.get(db, oauth.PROVIDERS[InboxProvider(provider)])


@router.put("/sign-in/{provider}", response_model=PlatformSignInOut)
def set_sign_in(
    provider: SignInProvider,
    body: SetSignInClientRequest,
    admin: PlatformAdmin,
    db: DbSession,
    limiter: Limiter,
) -> PlatformSignInOut:
    """The provider is asked whether it knows a new client ID or secret before they are
    saved."""
    settings = sign_in_clients.update(
        db,
        oauth.PROVIDERS[InboxProvider(provider)],
        client_id=body.client_id,
        client_secret=body.client_secret.get_secret_value() if body.client_secret else None,
        actor=admin,
        limiter=limiter,
    )
    db.commit()
    return settings


@router.delete("/sign-in/{provider}", response_model=PlatformSignInOut)
def remove_sign_in(
    provider: SignInProvider, admin: PlatformAdmin, db: DbSession
) -> PlatformSignInOut:
    """Back to the client in the environment (GOOGLE_OAUTH_*, MICROSOFT_OAUTH_*)."""
    settings = sign_in_clients.remove(db, oauth.PROVIDERS[InboxProvider(provider)], actor=admin)
    db.commit()
    return settings
