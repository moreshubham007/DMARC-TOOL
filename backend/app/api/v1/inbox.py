"""Master inbox: the organization's connected mailboxes.

Mailboxes belong to the caller's current organization and, within it, are visible only to
the members given access (and to those who may manage them). Anything else is answered
like a missing mailbox (404).
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from app.api.deps import CurrentOrg, DbSession, require
from app.core.rate_limit import RateLimiter, get_rate_limiter
from app.schemas.inbox import (
    ConnectMailboxRequest,
    MailboxOut,
    MailServerIn,
    ReconnectMailboxRequest,
    UpdateMailboxRequest,
)
from app.services import inbox_service
from app.services.inbox_service import MailboxView, MailServer, MailServerCheck
from app.services.org_service import OrgContext
from app.services.permissions import Permission

router = APIRouter(prefix="/inbox", tags=["inbox"])

Limiter = Annotated[RateLimiter, Depends(get_rate_limiter)]
Connector = Annotated[OrgContext, Depends(require(Permission.INBOX_CONNECT))]


def get_mail_server_check() -> MailServerCheck:
    return inbox_service.check_mail_server


ServerCheck = Annotated[MailServerCheck, Depends(get_mail_server_check)]


def _server(body: MailServerIn, email_address: str) -> MailServer:
    smtp_host = (body.smtp_host or "").strip() or None
    return MailServer(
        imap_host=body.imap_host.strip(),
        imap_port=body.imap_port,
        smtp_host=smtp_host,
        smtp_port=body.smtp_port if smtp_host else None,
        username=(body.username or "").strip() or email_address.strip(),
    )


def _limit_sign_ins(limiter: RateLimiter, ctx: OrgContext) -> None:
    # Each attempt signs in to a mail server: limited so nobody can guess passwords through us.
    limiter.hit("inbox-sign-in", str(ctx.user.id), limit=10, window_seconds=3600)


def _out(view: MailboxView) -> MailboxOut:
    account = view.account
    return MailboxOut(
        id=account.id,
        provider=account.provider,
        email_address=account.email_address,
        display_name=account.display_name,
        imap_host=account.imap_host,
        imap_port=account.imap_port,
        smtp_host=account.smtp_host,
        smtp_port=account.smtp_port,
        username=account.username,
        status=account.status,
        last_error=account.last_error,
        last_synced_at=account.last_synced_at,
        created_at=account.created_at,
        connected_by=view.connected_by,
        has_access=view.has_access,
        can_manage=view.can_manage,
    )


@router.get("/accounts", response_model=list[MailboxOut])
def list_accounts(ctx: CurrentOrg, db: DbSession) -> list[MailboxOut]:
    return [_out(view) for view in inbox_service.list_mailboxes(db, ctx)]


@router.post("/accounts", status_code=status.HTTP_201_CREATED, response_model=MailboxOut)
def connect_account(
    body: ConnectMailboxRequest,
    ctx: Connector,
    db: DbSession,
    check: ServerCheck,
    limiter: Limiter,
) -> MailboxOut:
    _limit_sign_ins(limiter, ctx)
    account = inbox_service.connect_mailbox(
        db,
        ctx,
        email_address=body.email_address,
        display_name=body.display_name,
        server=_server(body, body.email_address),
        password=body.password.get_secret_value(),
        check=check,
    )
    db.commit()
    return _out(inbox_service.get_view(db, ctx, account.id))


@router.patch("/accounts/{account_id}", response_model=MailboxOut)
def update_account(
    account_id: uuid.UUID, body: UpdateMailboxRequest, ctx: CurrentOrg, db: DbSession
) -> MailboxOut:
    inbox_service.update_mailbox(
        db,
        ctx,
        account_id,
        display_name=(
            body.display_name if "display_name" in body.model_fields_set else inbox_service.UNSET
        ),
        paused=body.paused,
    )
    db.commit()
    return _out(inbox_service.get_view(db, ctx, account_id))


@router.post("/accounts/{account_id}/reconnect", response_model=MailboxOut)
def reconnect_account(
    account_id: uuid.UUID,
    body: ReconnectMailboxRequest,
    ctx: CurrentOrg,
    db: DbSession,
    check: ServerCheck,
    limiter: Limiter,
) -> MailboxOut:
    email_address = inbox_service.get_view(db, ctx, account_id).account.email_address  # 404 first
    _limit_sign_ins(limiter, ctx)
    inbox_service.reconnect_mailbox(
        db,
        ctx,
        account_id,
        server=_server(body, email_address),
        password=body.password.get_secret_value(),
        check=check,
    )
    db.commit()
    return _out(inbox_service.get_view(db, ctx, account_id))


@router.delete("/accounts/{account_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_account(account_id: uuid.UUID, ctx: CurrentOrg, db: DbSession) -> Response:
    inbox_service.remove_mailbox(db, ctx, account_id)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
