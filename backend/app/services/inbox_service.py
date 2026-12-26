"""Connected mailboxes (the master inbox): connect, list, pause, reconnect and remove.

Who may do what:
- connect a mailbox: INBOX_CONNECT (analysts and above). The person who connects it can
  read it straight away;
- change or remove a mailbox, or choose who can read it: the person who connected it, or
  INBOX_MANAGE (admins and owners);
- members without access to a mailbox get 404, as for another organization's data.
"""

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import crypto
from app.database.models import InboxAccount, InboxAccountAccess, OrganizationMember, User
from app.database.models.enums import InboxAccountStatus, InboxProvider, MemberRole
from app.inbox import oauth, smtp
from app.inbox.hosts import IMAP_PORTS, SMTP_PORTS, public_addresses
from app.inbox.imap_client import ImapClient, ImapError
from app.services import billing_service
from app.services.audit import record_audit
from app.services.email_address import normalize_email
from app.services.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnavailableError,
    ValidationError,
)
from app.services.org_service import OrgContext
from app.services.permissions import Permission, has_permission

UNSET: object = object()
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MailServer:
    imap_host: str
    imap_port: int
    smtp_host: str | None  # None: the mailbox can be read but not replied from
    smtp_port: int | None
    username: str


# Signs in with the details and returns them with the server names normalized, or raises
# ValidationError with a message for the user. Tests pass a fake.
MailServerCheck = Callable[[MailServer, str], MailServer]


def check_mail_server(server: MailServer, password: str) -> MailServer:
    imap_host, imap_addresses = public_addresses(server.imap_host, server.imap_port, IMAP_PORTS)
    smtp_host: str | None = None
    smtp_addresses: list[str] = []
    if server.smtp_host:
        smtp_host, smtp_addresses = public_addresses(
            server.smtp_host, server.smtp_port or 0, SMTP_PORTS
        )
    try:
        ImapClient.open(
            imap_host, imap_addresses, server.imap_port, username=server.username, password=password
        ).close()
        if smtp_host and server.smtp_port:
            smtp.check_login(
                smtp_host,
                smtp_addresses,
                server.smtp_port,
                username=server.username,
                password=password,
            )
    except (ImapError, smtp.SmtpError) as exc:
        raise ValidationError(str(exc)) from exc
    return replace(server, imap_host=imap_host, smtp_host=smtp_host)


@dataclass(frozen=True)
class MailboxView:
    account: InboxAccount
    connected_by: str | None  # their email address
    has_access: bool  # may read its mail
    can_manage: bool


def _can_manage(ctx: OrgContext, account: InboxAccount) -> bool:
    return has_permission(ctx.role, Permission.INBOX_MANAGE) or (
        account.created_by_user_id == ctx.user.id
        and has_permission(ctx.role, Permission.INBOX_CONNECT)
    )


def granted_accounts(db: Session, ctx: OrgContext) -> set[uuid.UUID]:
    return set(
        db.scalars(
            select(InboxAccountAccess.account_id).where(
                InboxAccountAccess.organization_id == ctx.organization.id,
                InboxAccountAccess.user_id == ctx.user.id,
            )
        )
    )


def list_mailboxes(db: Session, ctx: OrgContext) -> list[MailboxView]:
    granted = granted_accounts(db, ctx)
    rows = db.execute(
        select(InboxAccount, User.email)
        .outerjoin(User, User.id == InboxAccount.created_by_user_id)
        .where(InboxAccount.organization_id == ctx.organization.id)
        .order_by(InboxAccount.email_address)
    ).all()
    views = [
        MailboxView(account, email, account.id in granted, _can_manage(ctx, account))
        for account, email in rows
    ]
    return [v for v in views if v.has_access or v.can_manage]


def get_view(db: Session, ctx: OrgContext, account_id: uuid.UUID) -> MailboxView:
    for view in list_mailboxes(db, ctx):
        if view.account.id == account_id:
            return view
    raise NotFoundError("Mailbox not found.")


def _manageable(db: Session, ctx: OrgContext, account_id: uuid.UUID) -> InboxAccount:
    account = db.scalar(
        select(InboxAccount).where(
            InboxAccount.id == account_id, InboxAccount.organization_id == ctx.organization.id
        )
    )
    if account is None:
        raise NotFoundError("Mailbox not found.")
    if _can_manage(ctx, account):
        return account
    if account.id in granted_accounts(db, ctx):
        raise PermissionDeniedError(
            "Only the person who connected this mailbox, or an admin, can change it."
        )
    raise NotFoundError("Mailbox not found.")


def connect_mailbox(
    db: Session,
    ctx: OrgContext,
    *,
    email_address: str,
    display_name: str | None,
    server: MailServer,
    password: str,
    check: MailServerCheck,
    sync_from: datetime | None = None,
) -> InboxAccount:
    ctx.require(Permission.INBOX_CONNECT)
    email = normalize_email(email_address)
    if _connected(db, ctx, email):
        raise ConflictError(f"{email} is already connected.")
    billing_service.enforce_mailbox_limit(db, ctx.organization.id)
    credentials = crypto.encrypt(password)  # before signing in: fails if keys are missing
    server = check(server, password)
    return _add(
        db,
        ctx,
        InboxAccount(
            provider=InboxProvider.IMAP,
            email_address=email,
            display_name=(display_name or "").strip() or None,
            imap_host=server.imap_host,
            imap_port=server.imap_port,
            smtp_host=server.smtp_host,
            smtp_port=server.smtp_port if server.smtp_host else None,
            username=server.username,
            credentials_encrypted=credentials,
            sync_from=_sync_start(sync_from),
        ),
    )


def _sync_start(value: datetime | None) -> datetime | None:
    """Never later than now: "from now on" comes with the browser's clock."""
    return min(value, datetime.now(UTC)) if value else None


def _connected(db: Session, ctx: OrgContext, email: str) -> bool:
    return (
        db.scalar(
            select(InboxAccount.id).where(
                InboxAccount.organization_id == ctx.organization.id,
                InboxAccount.email_address == email,
            )
        )
        is not None
    )


def _add(db: Session, ctx: OrgContext, account: InboxAccount) -> InboxAccount:
    """Save a new mailbox. The person who connected it can read it straight away."""
    account.organization_id = ctx.organization.id
    account.status = InboxAccountStatus.SYNCING
    account.created_by_user_id = ctx.user.id
    db.add(account)
    db.flush()
    db.add(
        InboxAccountAccess(
            organization_id=ctx.organization.id,
            account_id=account.id,
            user_id=ctx.user.id,
            granted_by_user_id=ctx.user.id,
        )
    )
    record_audit(
        db,
        action="inbox.account_connected",
        organization_id=ctx.organization.id,
        actor_user_id=ctx.user.id,
        target_type="inbox_account",
        target_id=account.id,
        details={"email_address": account.email_address},
    )
    db.flush()
    return account


def _reconnected(db: Session, ctx: OrgContext, account: InboxAccount) -> None:
    """After new sign-in details were saved on the mailbox: sync it again."""
    account.status = InboxAccountStatus.SYNCING
    account.last_error = None
    account.sync_lease_until = None
    record_audit(
        db,
        action="inbox.account_reconnected",
        organization_id=ctx.organization.id,
        actor_user_id=ctx.user.id,
        target_type="inbox_account",
        target_id=account.id,
        details={"email_address": account.email_address},
    )
    db.flush()


def update_mailbox(
    db: Session,
    ctx: OrgContext,
    account_id: uuid.UUID,
    *,
    display_name: str | None | object = UNSET,
    paused: bool | None = None,
) -> InboxAccount:
    account = _manageable(db, ctx, account_id)
    if display_name is not UNSET:
        account.display_name = str(display_name or "").strip() or None
    if paused is True:
        account.status = InboxAccountStatus.PAUSED
        account.sync_lease_until = None
    elif paused is False and account.status == InboxAccountStatus.PAUSED:
        account.status = InboxAccountStatus.SYNCING
    db.flush()
    return account


def reconnect_mailbox(
    db: Session,
    ctx: OrgContext,
    account_id: uuid.UUID,
    *,
    server: MailServer,
    password: str,
    check: MailServerCheck,
) -> InboxAccount:
    account = _manageable(db, ctx, account_id)
    if account.provider != InboxProvider.IMAP:
        raise ValidationError(
            f"{account.email_address} signs in with {account.provider.value.title()}: "
            "reconnect it with that button."
        )
    credentials = crypto.encrypt(password)
    server = check(server, password)
    account.imap_host, account.imap_port = server.imap_host, server.imap_port
    account.smtp_host = server.smtp_host
    account.smtp_port = server.smtp_port if server.smtp_host else None
    account.username = server.username
    account.credentials_encrypted = credentials
    _reconnected(db, ctx, account)
    return account


# How a sign-in with Google ended, for the Mailboxes page to explain. A code rather than a
# message: anyone can make a link with any text in it.
SignInOutcome = Literal[
    "connected", "reconnected", "expired", "scope", "wrong_account", "exists", "limit", "failed"
]


def start_sign_in(
    db: Session,
    ctx: OrgContext,
    provider: oauth.Provider,
    account_id: uuid.UUID | None,
    sync_from: datetime | None = None,
) -> str:
    """The provider's sign-in page: to connect a new mailbox (copying mail from `sync_from`),
    or to reconnect `account_id`."""
    if not oauth.configured(db, provider):
        raise UnavailableError(f"{provider.label} sign-in is not set up on this server.")
    login_hint = None
    if account_id is None:
        ctx.require(Permission.INBOX_CONNECT)
        billing_service.enforce_mailbox_limit(db, ctx.organization.id)  # said before, not after
    else:
        account = _manageable(db, ctx, account_id)
        if account.provider != provider.name:
            raise ValidationError(f"{account.email_address} doesn't sign in with {provider.label}.")
        login_hint = account.email_address
    state = oauth.new_state(provider, ctx.user.id, ctx.organization.id, account_id, sync_from)
    return oauth.authorize_url(db, provider, state, login_hint=login_hint)


def finish_sign_in(
    db: Session, ctx: OrgContext, provider: oauth.Provider, *, code: str, state: str
) -> SignInOutcome:
    """Connect, or reconnect, the mailbox someone just signed in to. Nothing is saved when
    it fails."""
    try:
        flow = oauth.decode_state(state)
    except oauth.OAuthGrantError:
        return "expired"
    if (flow.provider, flow.user_id, flow.organization_id) != (
        provider.name,
        ctx.user.id,
        ctx.organization.id,
    ):
        return "expired"  # started by someone else, or in another organization
    try:
        grant = oauth.exchange(db, provider, code, flow.verifier)
    except oauth.OAuthScopeError:
        return "scope"
    except oauth.OAuthGrantError:
        return "expired"  # the code was used already, or waited too long
    except oauth.OAuthError as exc:
        logger.warning("%s sign-in failed: %s", provider.label, exc)
        return "failed"
    credentials = crypto.encrypt(grant.refresh_token)
    if flow.account_id is not None:
        try:
            account = _manageable(db, ctx, flow.account_id)
        except (NotFoundError, PermissionDeniedError):
            return "failed"  # removed, or their role changed, since they started
        if account.provider != provider.name:
            return "failed"
        if account.email_address != grant.email_address:
            return "wrong_account"
        account.credentials_encrypted = credentials
        _reconnected(db, ctx, account)
        return "reconnected"
    if not has_permission(ctx.role, Permission.INBOX_CONNECT):
        return "failed"
    if _connected(db, ctx, grant.email_address):
        return "exists"
    try:
        billing_service.enforce_mailbox_limit(db, ctx.organization.id)
    except ConflictError:
        return "limit"
    _add(
        db,
        ctx,
        InboxAccount(
            provider=provider.name,
            email_address=grant.email_address,
            imap_host=provider.imap_host,
            imap_port=993,
            username=grant.email_address,
            credentials_encrypted=credentials,
            sync_from=_sync_start(flow.sync_from),
        ),
    )
    return "connected"


def remove_mailbox(db: Session, ctx: OrgContext, account_id: uuid.UUID) -> None:
    """Disconnect a mailbox. Its copied folders, mail and access grants go with it."""
    account = _manageable(db, ctx, account_id)
    record_audit(
        db,
        action="inbox.account_removed",
        organization_id=ctx.organization.id,
        actor_user_id=ctx.user.id,
        target_type="inbox_account",
        target_id=account.id,
        details={"email_address": account.email_address},
    )
    db.delete(account)
    db.flush()


def list_access(
    db: Session, ctx: OrgContext, account_id: uuid.UUID
) -> list[tuple[User, MemberRole, bool]]:
    """Every member of the organization, and whether they may read the mailbox."""
    account = _manageable(db, ctx, account_id)
    granted = set(
        db.scalars(
            select(InboxAccountAccess.user_id).where(InboxAccountAccess.account_id == account.id)
        )
    )
    rows = db.execute(
        select(User, OrganizationMember.role)
        .join(OrganizationMember, OrganizationMember.user_id == User.id)
        .where(OrganizationMember.organization_id == ctx.organization.id)
        .order_by(User.email)
    ).all()
    return [(user, role, user.id in granted) for user, role in rows]


def set_access(
    db: Session, ctx: OrgContext, account_id: uuid.UUID, user_ids: list[uuid.UUID]
) -> None:
    """Let exactly `user_ids` read the mailbox. Each grant and removal is audited."""
    account = _manageable(db, ctx, account_id)
    members = dict(
        db.execute(
            select(OrganizationMember.user_id, User.email)
            .join(User, User.id == OrganizationMember.user_id)
            .where(OrganizationMember.organization_id == ctx.organization.id)
        ).all()
    )
    wanted = set(user_ids)
    if wanted - members.keys():
        raise ValidationError("Only members of this organization can be given access.")
    current = {
        grant.user_id: grant
        for grant in db.scalars(
            select(InboxAccountAccess).where(InboxAccountAccess.account_id == account.id)
        )
    }
    for user_id in wanted - current.keys():
        db.add(
            InboxAccountAccess(
                organization_id=ctx.organization.id,
                account_id=account.id,
                user_id=user_id,
                granted_by_user_id=ctx.user.id,
            )
        )
    for user_id in current.keys() - wanted:
        db.delete(current[user_id])
    for action, changed in (
        ("inbox.access_granted", wanted - current.keys()),
        ("inbox.access_revoked", current.keys() - wanted),
    ):
        for user_id in changed:
            record_audit(
                db,
                action=action,
                organization_id=ctx.organization.id,
                actor_user_id=ctx.user.id,
                target_type="inbox_account",
                target_id=account.id,
                details={"email_address": account.email_address, "member": members[user_id]},
            )
    db.flush()
