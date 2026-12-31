"""Authentication endpoints (plan §9). Thin: validate, rate-limit, call service, commit."""

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response, status

from app.api.deps import CurrentAuth, DbSession, client_ip
from app.core import security
from app.core.config import get_settings
from app.core.rate_limit import RateLimiter, get_rate_limiter
from app.database.models import User, UserSession
from app.schemas.auth import (
    EmailRequest,
    LoginRequest,
    MeResponse,
    Message,
    OrganizationSummary,
    RegisterRequest,
    ResetPasswordRequest,
    SignUpCheck,
    TokenRequest,
    UpdateMeRequest,
    UserOut,
)
from app.services import (
    announcement_service,
    auth_service,
    inbox_mail_service,
    org_service,
    turnstile,
)
from app.services.email import EmailSender, get_email_sender, send_safely

router = APIRouter(prefix="/auth", tags=["auth"])

Limiter = Annotated[RateLimiter, Depends(get_rate_limiter)]
Mailer = Annotated[EmailSender, Depends(get_email_sender)]

HOUR = 3600
QUARTER = 900
CHECK_EMAIL = "If the details are valid, we have sent you an email with the next step."


def _me(db: DbSession, user: User, session: UserSession) -> MeResponse:
    organizations = org_service.list_user_organizations(db, user.id)
    current = next(
        (org.slug for org, _ in organizations if org.id == session.current_organization_id),
        None,
    )
    return MeResponse(
        user=UserOut(
            email=user.email,
            full_name=user.full_name,
            email_verified=user.email_verified_at is not None,
            is_platform_admin=user.is_platform_admin,
            time_zone=user.time_zone,
        ),
        organizations=[
            OrganizationSummary(slug=org.slug, name=org.name, role=role, status=org.status)
            for org, role in organizations
        ],
        current_organization=current,
        csrf_token=security.csrf_token_for(session.token_hash),
        unacknowledged_updates=announcement_service.count_unacknowledged(db, user),
        inbox_unread=(
            inbox_mail_service.count_unread(db, session.current_organization_id, user.id)
            if session.current_organization_id
            else 0
        ),
    )


def _set_session_cookies(response: Response, raw_token: str, token_hash: str) -> None:
    settings = get_settings()
    common = {
        "max_age": settings.session_max_age_days * 86400,
        "secure": settings.cookies_secure,
        "samesite": "lax",
        "path": "/",
    }
    response.set_cookie(settings.session_cookie_name, raw_token, httponly=True, **common)  # type: ignore[arg-type]
    # Readable by the frontend, which echoes it in the X-CSRF-Token header.
    response.set_cookie(
        settings.csrf_cookie_name,
        security.csrf_token_for(token_hash),
        httponly=False,
        **common,  # type: ignore[arg-type]
    )


def _clear_session_cookies(response: Response) -> None:
    settings = get_settings()
    for name in (settings.session_cookie_name, settings.csrf_cookie_name):
        response.delete_cookie(name, path="/", secure=settings.cookies_secure, samesite="lax")


@router.get("/register", response_model=SignUpCheck)
def sign_up_check() -> SignUpCheck:
    return SignUpCheck(turnstile_site_key=turnstile.site_key())


@router.post("/register", status_code=status.HTTP_202_ACCEPTED, response_model=Message)
def register(
    body: RegisterRequest,
    request: Request,
    db: DbSession,
    limiter: Limiter,
    mailer: Mailer,
    tasks: BackgroundTasks,
) -> Message:
    limiter.hit("register", client_ip(request), limit=10, window_seconds=HOUR)
    # Before the email limit, so a bot can't use up someone else's tries.
    turnstile.check(body.turnstile_token)
    # Every sign-up emails the address, registered or not.
    limiter.hit("register-email", body.email.strip(), limit=5, window_seconds=HOUR)
    email = auth_service.register(
        db,
        email=body.email,
        password=body.password,
        full_name=body.full_name,
    )
    db.commit()
    tasks.add_task(send_safely, mailer, email)
    # Same response whether or not the address was already registered.
    return Message(detail=CHECK_EMAIL)


@router.post("/verify-email", response_model=Message)
def verify_email(body: TokenRequest, request: Request, db: DbSession, limiter: Limiter) -> Message:
    limiter.hit("verify", client_ip(request), limit=30, window_seconds=QUARTER)
    auth_service.verify_email(db, body.token)
    db.commit()
    return Message(detail="Your email address is verified.")


@router.post("/resend-verification", status_code=status.HTTP_202_ACCEPTED, response_model=Message)
def resend_verification(
    auth: CurrentAuth, db: DbSession, limiter: Limiter, mailer: Mailer, tasks: BackgroundTasks
) -> Message:
    limiter.hit("resend", str(auth.user.id), limit=5, window_seconds=HOUR)
    email = auth_service.resend_verification(db, auth.user)
    db.commit()
    if email is not None:
        tasks.add_task(send_safely, mailer, email)
    return Message(detail=CHECK_EMAIL)


@router.post("/login", response_model=MeResponse)
def login(
    body: LoginRequest, request: Request, response: Response, db: DbSession, limiter: Limiter
) -> MeResponse:
    limiter.hit("login-ip", client_ip(request), limit=30, window_seconds=QUARTER)
    limiter.hit("login-email", body.email.strip(), limit=10, window_seconds=QUARTER)
    result = auth_service.login(db, email=body.email, password=body.password)
    db.commit()
    _set_session_cookies(response, result.session_token, result.session.token_hash)
    return _me(db, result.user, result.session)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(auth: CurrentAuth, db: DbSession, response: Response) -> Response:
    auth_service.logout(db, auth.session)
    db.commit()
    response.status_code = status.HTTP_204_NO_CONTENT
    _clear_session_cookies(response)
    return response


@router.post("/forgot-password", status_code=status.HTTP_202_ACCEPTED, response_model=Message)
def forgot_password(
    body: EmailRequest,
    request: Request,
    db: DbSession,
    limiter: Limiter,
    mailer: Mailer,
    tasks: BackgroundTasks,
) -> Message:
    limiter.hit("forgot-ip", client_ip(request), limit=10, window_seconds=HOUR)
    limiter.hit("forgot-email", body.email.strip(), limit=5, window_seconds=HOUR)
    email = auth_service.forgot_password(db, email=body.email)
    db.commit()
    if email is not None:
        tasks.add_task(send_safely, mailer, email)
    return Message(detail=CHECK_EMAIL)


@router.post("/reset-password", response_model=Message)
def reset_password(
    body: ResetPasswordRequest, request: Request, db: DbSession, limiter: Limiter
) -> Message:
    limiter.hit("reset", client_ip(request), limit=20, window_seconds=QUARTER)
    auth_service.reset_password(db, token=body.token, new_password=body.password)
    db.commit()
    return Message(detail="Your password has been changed. Sign in with the new password.")


@router.get("/me", response_model=MeResponse)
def me(auth: CurrentAuth, db: DbSession) -> MeResponse:
    return _me(db, auth.user, auth.session)


@router.patch("/me", response_model=MeResponse)
def update_me(body: UpdateMeRequest, auth: CurrentAuth, db: DbSession) -> MeResponse:
    auth.user.time_zone = body.time_zone
    db.commit()
    return _me(db, auth.user, auth.session)
