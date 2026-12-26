"""The OAuth clients mailboxes sign in with, set by a platform admin (Platform → Settings →
Google APIs or Microsoft Entra). Until one is saved it is GOOGLE_OAUTH_* or MICROSOFT_OAUTH_*
from the environment.

Google and Microsoft tie every mailbox's sign-in to the client it was made with: after the
client ID changes, each of the provider's mailboxes must be reconnected. A new secret for the
same client keeps them signed in.
"""

import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import crypto
from app.core.config import get_settings
from app.core.rate_limit import RateLimiter, get_rate_limiter
from app.database.models import InboxAccount, PlatformOAuthClient, User
from app.inbox import oauth
from app.schemas.platform import PlatformSignInOut
from app.services.audit import record_audit
from app.services.errors import ValidationError

CHECKS_PER_HOUR = 10
_CLIENT_IDS = {
    # 1234567890-abc123.apps.googleusercontent.com; older ones have no "-abc123".
    oauth.GOOGLE.name: (
        re.compile(r"[0-9A-Za-z_-]+\.apps\.googleusercontent\.com"),
        "That isn't an OAuth client ID: it ends in .apps.googleusercontent.com.",
    ),
    oauth.MICROSOFT.name: (
        re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"),
        "That isn't an application (client) ID: it looks like "
        "00000000-0000-0000-0000-000000000000.",
    ),
}


def _row(db: Session, provider: oauth.Provider) -> PlatformOAuthClient | None:
    return db.scalar(
        select(PlatformOAuthClient).where(PlatformOAuthClient.provider == provider.name)
    )


def get(db: Session, provider: oauth.Provider) -> PlatformSignInOut:
    row = _row(db, provider)
    mailboxes = db.scalar(
        select(func.count()).select_from(InboxAccount).where(InboxAccount.provider == provider.name)
    )
    return PlatformSignInOut(
        saved=row is not None,
        environment_client=oauth.environment_client(provider) is not None,
        client_id=oauth.client_id(db, provider),
        redirect_uri=oauth.redirect_uri(provider),
        scope=provider.scope,
        app_url=get_settings().frontend_base_url.rstrip("/"),
        mailboxes=mailboxes or 0,
        updated_at=row.updated_at if row is not None else None,
    )


def update(
    db: Session,
    provider: oauth.Provider,
    *,
    client_id: str,
    client_secret: str | None,
    actor: User,
    limiter: RateLimiter | None = None,
) -> PlatformSignInOut:
    """Save the OAuth client once the provider knows it. Without a new secret, the saved one
    is kept (same client ID only)."""
    client_id = client_id.strip()
    pattern, wrong = _CLIENT_IDS[provider.name]
    if not pattern.fullmatch(client_id):
        raise ValidationError(wrong)
    row = _row(db, provider)
    secret = client_secret
    if secret is None and row is not None and row.client_id == client_id:
        try:
            secret = crypto.decrypt(row.client_secret_encrypted)
        except crypto.DecryptionError:
            secret = None
    if not secret:
        raise ValidationError("Paste the client secret.")
    if row is None or client_secret or client_id != row.client_id:
        # Saved only once the provider knows it: all its mailboxes sign in with it.
        (limiter or get_rate_limiter()).hit(
            f"{provider.name.value}-client-check",
            "platform",
            limit=CHECKS_PER_HOUR,
            window_seconds=3600,
        )
        try:
            oauth.check_client(provider, client_id, secret)
        except oauth.OAuthError as exc:
            raise ValidationError(str(exc)) from exc
    previous = row.client_id if row is not None else None
    if row is None:
        row = PlatformOAuthClient(provider=provider.name)
        db.add(row)
    row.client_id, row.updated_by_user_id = client_id, actor.id
    if client_secret:
        row.client_secret_encrypted = crypto.encrypt(client_secret)
    db.flush()
    record_audit(
        db,
        action="platform.oauth_client_updated",
        organization_id=None,
        actor_user_id=actor.id,
        target_type="platform_oauth_client",
        details={
            "provider": provider.name.value,
            "client_id": client_id,
            "previous_client_id": previous,
            "new_secret": bool(client_secret),
        },
    )
    return get(db, provider)


def remove(db: Session, provider: oauth.Provider, *, actor: User) -> PlatformSignInOut:
    """Back to the client in the environment, or no sign-in with the provider without one."""
    row = _row(db, provider)
    if row is not None:
        db.delete(row)
        db.flush()
        record_audit(
            db,
            action="platform.oauth_client_removed",
            organization_id=None,
            actor_user_id=actor.id,
            target_type="platform_oauth_client",
            details={"provider": provider.name.value, "client_id": row.client_id},
        )
    return get(db, provider)
