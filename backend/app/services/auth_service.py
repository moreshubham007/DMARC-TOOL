"""Registration, email verification, login sessions and password reset.

Account enumeration: register and forgot-password behave identically whether or not
the email exists (the caller always returns the same response; only the email sent
differs). Login returns one generic error and verifies a dummy hash for unknown users.

Functions flush but never commit; the API layer commits.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import security
from app.core.config import Settings, get_settings
from app.database.models import (
    Organization,
    OrganizationMember,
    User,
    UserSession,
    UserToken,
)
from app.database.models.enums import OrganizationStatus, UserTokenPurpose
from app.services import email as emails
from app.services.audit import record_audit
from app.services.email_address import normalize_email
from app.services.errors import AuthenticationError, ValidationError
from app.services.org_service import create_organization

SESSION_TOUCH_INTERVAL = timedelta(minutes=5)
_INVALID_LINK = "This link is invalid or has expired."


def _now() -> datetime:
    return datetime.now(UTC)


# --------------------------------------------------------------------------- validation


def validate_password(password: str, email: str) -> None:
    if len(password) < security.MIN_PASSWORD_LENGTH:
        raise ValidationError(
            f"Password must be at least {security.MIN_PASSWORD_LENGTH} characters."
        )
    if len(password) > security.MAX_PASSWORD_LENGTH:
        raise ValidationError(
            f"Password must be at most {security.MAX_PASSWORD_LENGTH} characters."
        )
    if password.strip().lower() in {email, email.split("@")[0]}:
        raise ValidationError("Password must not be your email address.")


# --------------------------------------------------------------------------- user tokens


def _issue_user_token(db: Session, user: User, purpose: UserTokenPurpose, ttl: timedelta) -> str:
    """Create a single-use token; earlier unused tokens of the same purpose stop working."""
    now = _now()
    db.execute(
        update(UserToken)
        .where(
            UserToken.user_id == user.id, UserToken.purpose == purpose, UserToken.used_at.is_(None)
        )
        .values(used_at=now)
    )
    raw = security.new_token()
    db.add(
        UserToken(
            user_id=user.id,
            purpose=purpose,
            token_hash=security.hash_token(raw),
            expires_at=now + ttl,
        )
    )
    db.flush()
    return raw


def _consume_user_token(db: Session, raw: str, purpose: UserTokenPurpose) -> User:
    token = db.scalar(
        select(UserToken)
        .where(UserToken.token_hash == security.hash_token(raw), UserToken.purpose == purpose)
        .with_for_update()
    )
    now = _now()
    if token is None or token.used_at is not None or token.expires_at <= now:
        raise ValidationError(_INVALID_LINK)
    token.used_at = now
    user = db.get(User, token.user_id)
    if user is None or not user.is_active:
        raise ValidationError(_INVALID_LINK)
    return user


# --------------------------------------------------------------------------- registration


def register(
    db: Session,
    *,
    email: str,
    password: str,
    full_name: str | None,
    organization_name: str,
    settings: Settings | None = None,
) -> emails.OutgoingEmail:
    """Create user + organization (as owner). Returns the email to send.

    If the address is already registered nothing is created and a notice email is
    returned instead, so the HTTP response cannot reveal that the account exists.
    """
    settings = settings or get_settings()
    email = normalize_email(email)
    validate_password(password, email)

    if db.scalar(select(User.id).where(User.email == email)) is not None:
        return emails.already_registered_email(email)

    user = User(
        email=email,
        password_hash=security.hash_password(password),
        full_name=(full_name or "").strip()[:200] or None,
    )
    try:
        with db.begin_nested():
            db.add(user)
            db.flush()
    except IntegrityError:  # concurrent registration with the same email
        return emails.already_registered_email(email)

    organization = create_organization(db, name=organization_name, owner=user)
    record_audit(
        db,
        action="user.registered",
        organization_id=organization.id,
        actor_user_id=user.id,
        target_type="user",
        target_id=user.id,
    )
    token = _issue_user_token(
        db,
        user,
        UserTokenPurpose.EMAIL_VERIFICATION,
        timedelta(hours=settings.email_verification_ttl_hours),
    )
    return emails.verification_email(email, token)


def verify_email(db: Session, token: str) -> User:
    user = _consume_user_token(db, token, UserTokenPurpose.EMAIL_VERIFICATION)
    if user.email_verified_at is None:
        user.email_verified_at = _now()
        record_audit(
            db,
            action="user.email_verified",
            organization_id=None,
            actor_user_id=user.id,
            target_type="user",
            target_id=user.id,
        )
    db.flush()
    return user


def resend_verification(
    db: Session, user: User, settings: Settings | None = None
) -> emails.OutgoingEmail | None:
    if user.email_verified_at is not None:
        return None
    settings = settings or get_settings()
    token = _issue_user_token(
        db,
        user,
        UserTokenPurpose.EMAIL_VERIFICATION,
        timedelta(hours=settings.email_verification_ttl_hours),
    )
    return emails.verification_email(user.email, token)


# --------------------------------------------------------------------------- sessions


@dataclass(frozen=True)
class LoginResult:
    user: User
    session: UserSession
    session_token: str  # raw value for the cookie; never stored or logged


def _default_organization_id(db: Session, user_id: uuid.UUID) -> uuid.UUID | None:
    return db.scalar(
        select(OrganizationMember.organization_id)
        .join(Organization, Organization.id == OrganizationMember.organization_id)
        .where(
            OrganizationMember.user_id == user_id,
            Organization.status == OrganizationStatus.ACTIVE,
        )
        .order_by(OrganizationMember.created_at)
        .limit(1)
    )


def login(
    db: Session, *, email: str, password: str, settings: Settings | None = None
) -> LoginResult:
    settings = settings or get_settings()
    try:
        normalized: str | None = normalize_email(email)
    except ValidationError:
        normalized = None
    user = db.scalar(select(User).where(User.email == normalized)) if normalized else None

    valid = security.verify_password(user.password_hash if user else None, password)
    if user is None or not valid or not user.is_active:
        raise AuthenticationError("Incorrect email or password.")

    if security.password_needs_rehash(user.password_hash):
        user.password_hash = security.hash_password(password)

    now = _now()
    raw = security.new_token()
    session = UserSession(
        user_id=user.id,
        token_hash=security.hash_token(raw),
        current_organization_id=_default_organization_id(db, user.id),
        last_seen_at=now,
        expires_at=now + timedelta(days=settings.session_max_age_days),
    )
    db.add(session)
    record_audit(
        db,
        action="user.login",
        organization_id=None,
        actor_user_id=user.id,
        target_type="user",
        target_id=user.id,
    )
    db.flush()
    return LoginResult(user, session, raw)


def authenticate_session(
    db: Session, raw_token: str, settings: Settings | None = None
) -> tuple[UserSession, User, bool]:
    """Return (session, user, touched). `touched` means last_seen_at was updated."""
    settings = settings or get_settings()
    session = db.scalar(
        select(UserSession).where(UserSession.token_hash == security.hash_token(raw_token))
    )
    now = _now()
    idle = timedelta(hours=settings.session_idle_timeout_hours)
    if (
        session is None
        or session.revoked_at is not None
        or session.expires_at <= now
        or session.last_seen_at + idle <= now
    ):
        raise AuthenticationError("Your session has expired. Please sign in again.")
    user = db.get(User, session.user_id)
    if user is None or not user.is_active:
        raise AuthenticationError("Your session has expired. Please sign in again.")
    touched = now - session.last_seen_at > SESSION_TOUCH_INTERVAL
    if touched:
        session.last_seen_at = now
    return session, user, touched


def logout(db: Session, session: UserSession) -> None:
    session.revoked_at = _now()
    db.flush()


def _revoke_all_sessions(db: Session, user_id: uuid.UUID) -> None:
    db.execute(
        update(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=_now())
    )


# --------------------------------------------------------------------------- password reset


def forgot_password(
    db: Session, *, email: str, settings: Settings | None = None
) -> emails.OutgoingEmail | None:
    """Returns the reset email to send, or None (unknown/inactive account)."""
    settings = settings or get_settings()
    try:
        normalized = normalize_email(email)
    except ValidationError:
        return None
    user = db.scalar(select(User).where(User.email == normalized))
    if user is None or not user.is_active:
        return None
    token = _issue_user_token(
        db,
        user,
        UserTokenPurpose.PASSWORD_RESET,
        timedelta(minutes=settings.password_reset_ttl_minutes),
    )
    return emails.password_reset_email(user.email, token)


def reset_password(db: Session, *, token: str, new_password: str) -> User:
    user = _consume_user_token(db, token, UserTokenPurpose.PASSWORD_RESET)
    validate_password(new_password, user.email)
    user.password_hash = security.hash_password(new_password)
    if user.email_verified_at is None:
        # Using a link sent to the address proves control of it.
        user.email_verified_at = _now()
    _revoke_all_sessions(db, user.id)  # sign out everywhere, including an attacker
    record_audit(
        db,
        action="user.password_reset",
        organization_id=None,
        actor_user_id=user.id,
        target_type="user",
        target_id=user.id,
    )
    db.flush()
    return user
