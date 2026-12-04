"""Central mailbox configuration and credentials.

The mailbox_accounts row stores only a *reference* to the password
(`credential_ref`); the secret itself comes from deployment secrets (env / .env /
secret manager injected as env). It is never written to the database or logs.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.database.models import MailboxAccount
from app.database.models.enums import MailboxProvider

CENTRAL_MAILBOX_NAME = "central"
# Allow-list: references can only point at known secret settings.
_CREDENTIAL_REFS = {"setting:IMAP_PASSWORD": "imap_password"}


class CredentialError(Exception):
    pass


def resolve_credential(ref: str, settings: Settings) -> str:
    attr = _CREDENTIAL_REFS.get(ref)
    if attr is None:
        raise CredentialError("unknown credential reference")
    value: str = getattr(settings, attr).get_secret_value()
    if not value:
        raise CredentialError("credential is not configured")
    return value


def ensure_central_mailbox(db: Session, settings: Settings) -> MailboxAccount:
    """Create or update the central mailbox row from settings (no secret stored)."""
    mailbox = db.scalar(select(MailboxAccount).where(MailboxAccount.name == CENTRAL_MAILBOX_NAME))
    if mailbox is None:
        mailbox = MailboxAccount(name=CENTRAL_MAILBOX_NAME, provider=MailboxProvider.IMAP)
        db.add(mailbox)
    mailbox.host = settings.imap_host
    mailbox.port = settings.imap_port
    mailbox.username = settings.imap_username
    mailbox.credential_ref = "setting:IMAP_PASSWORD"
    db.flush()
    return mailbox
