"""Request dependencies: authentication, CSRF, email verification, organization
context and role permissions. All authorization is decided here and in services,
never by the frontend (plan §4.2)."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core import security
from app.core.config import get_settings
from app.database.models import User, UserSession
from app.database.session import get_db
from app.services import auth_service, org_service
from app.services.errors import AuthenticationError, PermissionDeniedError
from app.services.org_service import OrgContext
from app.services.permissions import Permission

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
CSRF_HEADER = "X-CSRF-Token"

DbSession = Annotated[Session, Depends(get_db)]


@dataclass(frozen=True)
class AuthContext:
    session: UserSession
    user: User


def get_auth(request: Request, db: DbSession) -> AuthContext:
    token = request.cookies.get(get_settings().session_cookie_name)
    if not token:
        raise AuthenticationError("Sign in to continue.")
    session, user, touched = auth_service.authenticate_session(db, token)
    if request.method not in SAFE_METHODS and not security.csrf_token_valid(
        session.token_hash, request.headers.get(CSRF_HEADER)
    ):
        raise PermissionDeniedError("CSRF token missing or invalid.")
    if touched:
        db.commit()  # persist sliding last_seen_at
    return AuthContext(session, user)


CurrentAuth = Annotated[AuthContext, Depends(get_auth)]


def get_verified_auth(auth: CurrentAuth) -> AuthContext:
    if auth.user.email_verified_at is None:
        raise PermissionDeniedError("Verify your email address first.")
    return auth


VerifiedAuth = Annotated[AuthContext, Depends(get_verified_auth)]


def get_platform_admin(auth: VerifiedAuth) -> User:
    """Platform-wide operator access, crossing every tenant.

    Deliberately separate from OrgContext/Permission (which are always scoped to one
    organization): a platform admin may belong to zero, one or many organizations, and
    this check never depends on which one (if any) is currently selected. There is no
    HTTP path that can set `is_platform_admin`; see app/cli.py.
    """
    if not auth.user.is_platform_admin:
        raise PermissionDeniedError("You do not have permission to do this.")
    return auth.user


PlatformAdmin = Annotated[User, Depends(get_platform_admin)]


def get_org_context(auth: VerifiedAuth, db: DbSession) -> OrgContext:
    try:
        return org_service.resolve_context(db, auth.session, auth.user)
    except PermissionDeniedError:
        db.commit()  # persist a cleared current_organization_id
        raise


CurrentOrg = Annotated[OrgContext, Depends(get_org_context)]


def require(permission: Permission) -> Callable[[OrgContext], OrgContext]:
    def dependency(ctx: CurrentOrg) -> OrgContext:
        ctx.require(permission)
        return ctx

    return dependency


def client_ip(request: Request) -> str:
    # Behind the reverse proxy (Phase 8) run uvicorn with --proxy-headers and a
    # trusted --forwarded-allow-ips so this is the real client address.
    return request.client.host if request.client else "unknown"
