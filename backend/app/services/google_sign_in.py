"""The Google OAuth client mailboxes sign in with, set by a platform admin (Platform →
Google APIs). Until one is saved it is GOOGLE_OAUTH_* from the environment.

Google ties every mailbox's sign-in to the client it was made with: after the client ID
changes, each Google mailbox must be reconnected. A new secret for the same client keeps
them signed in.
"""

import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import crypto
from app.core.config import get_settings
from app.core.rate_limit import RateLimiter, get_rate_limiter
from app.database.models import InboxAccount, PlatformGoogleSettings, User
from app.database.models.enums import InboxProvider
from app.inbox import oauth
from app.schemas.platform import PlatformGoogleOut
from app.services.audit import record_audit
from app.services.errors import ValidationError

CHECKS_PER_HOUR = 10
# 1234567890-abc123.apps.googleusercontent.com; older ones have no "-abc123".
_CLIENT_ID = re.compile(r"[0-9A-Za-z_-]+\.apps\.googleusercontent\.com")


def _row(db: Session) -> PlatformGoogleSettings | None:
    return db.scalar(select(PlatformGoogleSettings))  # one row at most


def get(db: Session) -> PlatformGoogleOut:
    row = _row(db)
    config = get_settings()
    google_mailboxes = db.scalar(
        select(func.count())
        .select_from(InboxAccount)
        .where(InboxAccount.provider == InboxProvider.GOOGLE)
    )
    return PlatformGoogleOut(
        saved=row is not None,
        environment_client=bool(
            config.google_oauth_client_id and config.google_oauth_client_secret.get_secret_value()
        ),
        client_id=oauth.client_id(db, oauth.GOOGLE),
        redirect_uri=oauth.redirect_uri(oauth.GOOGLE),
        scope=oauth.GOOGLE.scope,
        app_url=config.frontend_base_url.rstrip("/"),
        google_mailboxes=google_mailboxes or 0,
        updated_at=row.updated_at if row is not None else None,
    )


def update(
    db: Session,
    *,
    client_id: str,
    client_secret: str | None,
    actor: User,
    limiter: RateLimiter | None = None,
) -> PlatformGoogleOut:
    """Save the OAuth client once Google knows it. Without a new secret, the saved one is
    kept (same client ID only)."""
    client_id = client_id.strip()
    if not _CLIENT_ID.fullmatch(client_id):
        raise ValidationError(
            "That isn't an OAuth client ID: it ends in .apps.googleusercontent.com."
        )
    row = _row(db)
    secret = client_secret
    if secret is None and row is not None and row.client_id == client_id:
        try:
            secret = crypto.decrypt(row.client_secret_encrypted)
        except crypto.DecryptionError:
            secret = None
    if not secret:
        raise ValidationError("Paste the client secret.")
    if row is None or client_secret or client_id != row.client_id:
        # Saved only once Google knows it: every Google mailbox signs in with it.
        (limiter or get_rate_limiter()).hit(
            "google-client-check", "platform", limit=CHECKS_PER_HOUR, window_seconds=3600
        )
        try:
            oauth.check_google_client(client_id, secret)
        except oauth.OAuthError as exc:
            raise ValidationError(str(exc)) from exc
    previous = row.client_id if row is not None else None
    if row is None:
        row = PlatformGoogleSettings()
        db.add(row)
    row.client_id, row.updated_by_user_id = client_id, actor.id
    if client_secret:
        row.client_secret_encrypted = crypto.encrypt(client_secret)
    db.flush()
    record_audit(
        db,
        action="platform.google_settings_updated",
        organization_id=None,
        actor_user_id=actor.id,
        target_type="platform_google_settings",
        details={
            "client_id": client_id,
            "previous_client_id": previous,
            "new_secret": bool(client_secret),
        },
    )
    return get(db)


def remove(db: Session, *, actor: User) -> PlatformGoogleOut:
    """Back to GOOGLE_OAUTH_* from the environment, or no Google sign-in without them."""
    row = _row(db)
    if row is not None:
        db.delete(row)
        db.flush()
        record_audit(
            db,
            action="platform.google_settings_removed",
            organization_id=None,
            actor_user_id=actor.id,
            target_type="platform_google_settings",
            details={"client_id": row.client_id},
        )
    return get(db)
