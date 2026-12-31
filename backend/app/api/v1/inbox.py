"""Master inbox: the organization's connected mailboxes and their mail.

Mailboxes belong to the caller's current organization and, within it, are visible only to
the members given access (and to those who may manage them). Their mail is readable only
with access. Anything else is answered like a missing mailbox (404).
"""

import logging
import uuid
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Path,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import RedirectResponse
from pydantic import AwareDatetime
from pydantic import ValidationError as PydanticValidationError

from app.api.deps import (
    CurrentOrg,
    DbSession,
    get_auth,
    get_org_context,
    get_verified_auth,
    require,
)
from app.core.rate_limit import RateLimiter, get_rate_limiter
from app.database.models import User
from app.database.models.enums import AiLabel, InboxProvider, MemberRole
from app.inbox import oauth
from app.inbox.imap_client import open_mailbox
from app.inbox.reply import Attachment
from app.inbox.send import send as send_mail
from app.schemas.inbox import (
    AccessMemberOut,
    ActionOut,
    AddressOut,
    ConnectMailboxRequest,
    FolderOut,
    MailboxOut,
    MailServerIn,
    MessageActionRequest,
    MessageOut,
    MessagePage,
    MessageSummaryOut,
    ReconnectMailboxRequest,
    RescheduleRequest,
    ScheduledOut,
    SendOut,
    SendRequest,
    SignatureOut,
    SignatureRequest,
    SignInClientOut,
    SignInOut,
    SignInRequest,
    SyncOut,
    UpdateAccessRequest,
    UpdateMailboxRequest,
    UpdateMessageRequest,
)
from app.services import inbox_mail_service, inbox_service
from app.services.errors import ServiceError
from app.services.inbox_mail_service import (
    FlagPush,
    MailOpener,
    MailSender,
    ScheduledQueue,
    SentFiler,
    Sort,
    SourceOpener,
    SyncQueue,
)
from app.services.inbox_service import MailboxView, MailServer, MailServerCheck
from app.services.org_service import OrgContext
from app.services.permissions import Permission

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/inbox", tags=["inbox"])

Limiter = Annotated[RateLimiter, Depends(get_rate_limiter)]
Connector = Annotated[OrgContext, Depends(require(Permission.INBOX_CONNECT))]


def get_mail_server_check() -> MailServerCheck:
    return inbox_service.check_mail_server


ServerCheck = Annotated[MailServerCheck, Depends(get_mail_server_check)]


def get_flag_push() -> FlagPush:
    return inbox_mail_service.queue_flag_push


def get_source_opener() -> SourceOpener:
    return open_mailbox


def get_mail_opener() -> MailOpener:
    return open_mailbox


def get_mail_sender() -> MailSender:
    return send_mail


def get_sent_filer() -> SentFiler:
    return inbox_mail_service.queue_filing


def get_scheduled_queue() -> ScheduledQueue:
    return inbox_mail_service.queue_scheduled


def get_sync_queue() -> SyncQueue:
    return inbox_mail_service.queue_syncs


PageSize = Annotated[int, Query(ge=1, le=100)]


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
        sync_from=account.sync_from,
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
        sync_from=body.sync_from,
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


SignInProvider = Literal["google", "microsoft"]


@router.get("/oauth/providers", response_model=list[InboxProvider])
def sign_in_providers(ctx: CurrentOrg, db: DbSession) -> list[InboxProvider]:
    """The providers this server can sign in to: their buttons are shown."""
    return [p.name for p in oauth.PROVIDERS.values() if oauth.configured(db, p)]


@router.get("/oauth/{provider}/client", response_model=SignInClientOut)
def sign_in_client(provider: SignInProvider, ctx: CurrentOrg, db: DbSession) -> SignInClientOut:
    """Our OAuth client, for a Google Workspace or Microsoft 365 admin to allow it."""
    chosen = oauth.PROVIDERS[InboxProvider(provider)]
    return SignInClientOut(
        client_id=oauth.client_id(db, chosen),
        admin_consent_url=oauth.admin_consent_url(db) if chosen is oauth.MICROSOFT else None,
    )


@router.post("/oauth/{provider}/start", response_model=SignInOut)
def start_sign_in(
    provider: SignInProvider,
    body: SignInRequest,
    ctx: CurrentOrg,
    db: DbSession,
    limiter: Limiter,
) -> SignInOut:
    """The provider's sign-in page, for the browser to go to. It comes back to the callback."""
    url = inbox_service.start_sign_in(
        db, ctx, oauth.PROVIDERS[InboxProvider(provider)], body.account_id, body.sync_from
    )
    _limit_sign_ins(limiter, ctx)
    return SignInOut(url=url)


@router.get("/oauth/{provider}/callback")
def finish_sign_in(
    provider: SignInProvider,
    request: Request,
    db: DbSession,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    error_description: str | None = None,
    admin_consent: str | None = None,
) -> RedirectResponse:
    """Where the provider sends the browser back after signing in. Goes on to /mailbox-sign-in
    with how it ended: that page hands it to the Mailboxes page that opened the sign-in window.

    A Microsoft 365 admin who approved Inbox Fairy for their organization (admin_consent_url)
    comes back here too, often without an account here: they go on to a public page instead."""
    if state == oauth.ADMIN_CONSENT_STATE:
        if admin_consent in ("True", "true") and not error:
            consent = "granted"
        elif error == "access_denied":
            consent = "declined"  # they cancelled
        else:
            consent = "failed"
            logger.info("Admin consent failed: %s %s", error, (error_description or "")[:300])
        return RedirectResponse(f"/admin-consent?outcome={consent}", status_code=303)
    ctx = get_org_context(get_verified_auth(get_auth(request, db)), db)  # CurrentOrg, by hand
    outcome: str
    if error == "access_denied":
        outcome = "denied"  # they cancelled
    elif error == "admin_policy_enforced":
        outcome = "blocked"  # their Google Workspace admin doesn't allow us
    elif error or not code or not state:
        outcome = "failed"
    else:
        try:
            outcome = inbox_service.finish_sign_in(
                db, ctx, oauth.PROVIDERS[InboxProvider(provider)], code=code, state=state
            )
            db.commit()
        except ServiceError as exc:
            logger.warning("Mailbox sign-in failed: %s", exc)
            outcome = "failed"
    return RedirectResponse(f"/mailbox-sign-in?oauth={outcome}", status_code=303)


@router.delete("/accounts/{account_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_account(account_id: uuid.UUID, ctx: CurrentOrg, db: DbSession) -> Response:
    inbox_service.remove_mailbox(db, ctx, account_id)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _access_out(rows: list[tuple[User, MemberRole, bool]]) -> list[AccessMemberOut]:
    return [
        AccessMemberOut(
            user_id=user.id,
            email=user.email,
            full_name=user.full_name,
            role=role,
            has_access=has_access,
        )
        for user, role, has_access in rows
    ]


@router.get("/accounts/{account_id}/access", response_model=list[AccessMemberOut])
def get_access(account_id: uuid.UUID, ctx: CurrentOrg, db: DbSession) -> list[AccessMemberOut]:
    return _access_out(inbox_service.list_access(db, ctx, account_id))


@router.put("/accounts/{account_id}/access", response_model=list[AccessMemberOut])
def set_access(
    account_id: uuid.UUID, body: UpdateAccessRequest, ctx: CurrentOrg, db: DbSession
) -> list[AccessMemberOut]:
    inbox_service.set_access(db, ctx, account_id, body.user_ids)
    db.commit()
    return _access_out(inbox_service.list_access(db, ctx, account_id))


@router.post("/accounts/sync", response_model=SyncOut)
def sync_now(
    ctx: CurrentOrg,
    db: DbSession,
    limiter: Limiter,
    queue: Annotated[SyncQueue, Depends(get_sync_queue)],
) -> SyncOut:
    """Check every mailbox the member may read for new mail now (Outlook's Send/Receive)."""
    account_ids = inbox_mail_service.request_sync(db, ctx, limiter)
    db.commit()
    queue(account_ids)
    return SyncOut(queued=len(account_ids))


@router.get("/folders", response_model=list[FolderOut])
def list_folders(ctx: CurrentOrg, db: DbSession) -> list[FolderOut]:
    return inbox_mail_service.list_folders(db, ctx)


@router.get("/messages", response_model=MessagePage)
def list_messages(
    ctx: CurrentOrg,
    db: DbSession,
    folder_id: uuid.UUID | None = None,  # default: every Inbox
    scope: Literal["inboxes", "all"] = "inboxes",  # without folder_id; all: every folder
    q: Annotated[str | None, Query(max_length=200)] = None,
    unread: bool = False,
    flagged: bool = False,
    has_attachments: bool = False,
    label: AiLabel | None = None,
    sort: Sort = "date",
    order: Literal["desc", "asc"] = "desc",
    cursor: Annotated[str | None, Query(max_length=100)] = None,  # a page's next_cursor
    page_size: PageSize = 50,
    conversations: bool = False,  # each conversation in a folder as one row
) -> MessagePage:
    return inbox_mail_service.list_messages(
        db,
        ctx,
        folder_id=folder_id,
        everywhere=scope == "all",
        q=q,
        unread=unread,
        flagged=flagged,
        has_attachments=has_attachments,
        label=label,
        sort=sort,
        ascending=order == "asc",
        cursor=cursor,
        page_size=page_size,
        conversations=conversations,
    )


@router.get("/messages/{message_id}", response_model=MessageOut)
def get_message(message_id: uuid.UUID, ctx: CurrentOrg, db: DbSession) -> MessageOut:
    return inbox_mail_service.get_message(db, ctx, message_id)


@router.get("/messages/{message_id}/thread", response_model=list[MessageSummaryOut])
def get_thread(message_id: uuid.UUID, ctx: CurrentOrg, db: DbSession) -> list[MessageSummaryOut]:
    """The message's conversation in its mailbox, from every folder, newest first."""
    return inbox_mail_service.get_thread(db, ctx, message_id)


@router.patch("/messages/{message_id}", response_model=MessageOut)
def update_message(
    message_id: uuid.UUID,
    body: UpdateMessageRequest,
    ctx: CurrentOrg,
    db: DbSession,
    push: Annotated[FlagPush, Depends(get_flag_push)],
) -> MessageOut:
    message, changed = inbox_mail_service.update_message(
        db, ctx, message_id, seen=body.seen, flagged=body.flagged
    )
    db.commit()
    if changed:
        push([message_id], changed)
    return message


@router.post("/messages/actions", response_model=ActionOut)
def act_on_messages(
    body: MessageActionRequest,
    ctx: CurrentOrg,
    db: DbSession,
    limiter: Limiter,
    push: Annotated[FlagPush, Depends(get_flag_push)],
    open_client: Annotated[MailOpener, Depends(get_mail_opener)],
) -> ActionOut:
    """Outlook's mail actions on up to 200 messages: read, flag, delete, archive, junk, move."""
    changed, pushes = inbox_mail_service.apply_action(
        db,
        ctx,
        body.ids,
        body.action,
        folder_id=body.folder_id,
        open_client=open_client,
        limiter=limiter,
        whole_threads=body.whole_threads,
    )
    db.commit()
    for message_ids, fields in pushes:
        push(message_ids, fields)
    return ActionOut(changed=changed)


def _uploads(files: list[UploadFile]) -> list[Attachment]:
    """The files, read up to what any mailbox may send (the service checks its own limit)."""
    room = inbox_mail_service.ATTACHMENTS_LIMIT
    found = []
    for upload in files:
        data = upload.file.read(room + 1)
        room -= len(data)
        if room < 0:
            raise inbox_mail_service.too_large(inbox_mail_service.ATTACHMENTS_LIMIT)
        name, kind = upload.filename or "attachment", upload.content_type or ""
        found.append(Attachment(name, kind or "application/octet-stream", data))
    return found


def _draft(payload: str) -> SendRequest:
    try:
        return SendRequest.model_validate_json(payload)
    except PydanticValidationError as exc:
        raise RequestValidationError(exc.errors(include_url=False)) from exc


@router.post("/send", response_model=SendOut)
def send(
    payload: Annotated[str, Form(max_length=1_000_000)],
    ctx: CurrentOrg,
    db: DbSession,
    limiter: Limiter,
    send: Annotated[MailSender, Depends(get_mail_sender)],
    open_source: Annotated[SourceOpener, Depends(get_source_opener)],
    file: Annotated[SentFiler, Depends(get_sent_filer)],
    files: Annotated[list[UploadFile] | None, File()] = None,
) -> SendOut:
    """Send mail written in the inbox: `payload` is the SendRequest as JSON, `files` the files
    to attach (multipart, as browsers upload files)."""
    result, filing = inbox_mail_service.send_mail(
        db,
        ctx,
        _draft(payload),
        _uploads(files or []),
        send=send,
        open_source=open_source,
        limiter=limiter,
    )
    db.commit()
    file(filing)
    return result


@router.get("/scheduled", response_model=list[ScheduledOut])
def list_scheduled(ctx: CurrentOrg, db: DbSession) -> list[ScheduledOut]:
    return inbox_mail_service.list_scheduled(db, ctx)


@router.post("/scheduled", response_model=ScheduledOut, status_code=status.HTTP_201_CREATED)
def schedule(
    payload: Annotated[str, Form(max_length=1_000_000)],
    send_at: Annotated[AwareDatetime, Form()],
    ctx: CurrentOrg,
    db: DbSession,
    limiter: Limiter,
    open_source: Annotated[SourceOpener, Depends(get_source_opener)],
    files: Annotated[list[UploadFile] | None, File()] = None,
) -> ScheduledOut:
    """Send mail later: the form of POST /send, and when."""
    result = inbox_mail_service.schedule_mail(
        db,
        ctx,
        _draft(payload),
        _uploads(files or []),
        send_at,
        open_source=open_source,
        limiter=limiter,
    )
    db.commit()
    return result


@router.patch("/scheduled/{scheduled_id}", status_code=status.HTTP_204_NO_CONTENT)
def reschedule(
    scheduled_id: uuid.UUID,
    body: RescheduleRequest,
    ctx: CurrentOrg,
    db: DbSession,
    queue: Annotated[ScheduledQueue, Depends(get_scheduled_queue)],
) -> None:
    inbox_mail_service.reschedule(db, ctx, scheduled_id, body.send_at)
    db.commit()
    if body.send_at is None:
        queue(scheduled_id)


@router.delete("/scheduled/{scheduled_id}", status_code=status.HTTP_204_NO_CONTENT)
def cancel_scheduled(scheduled_id: uuid.UUID, ctx: CurrentOrg, db: DbSession) -> None:
    inbox_mail_service.cancel_scheduled(db, ctx, scheduled_id)
    db.commit()


@router.get("/signatures", response_model=list[SignatureOut])
def list_signatures(ctx: CurrentOrg, db: DbSession) -> list[SignatureOut]:
    return inbox_mail_service.list_signatures(db, ctx)


@router.put("/signatures/{account_id}", response_model=SignatureOut)
def set_signature(
    account_id: uuid.UUID, body: SignatureRequest, ctx: CurrentOrg, db: DbSession
) -> SignatureOut:
    result = inbox_mail_service.set_signature(db, ctx, account_id, body.html)
    db.commit()
    return result


@router.get("/contacts", response_model=list[AddressOut])
def find_contacts(
    ctx: CurrentOrg, db: DbSession, q: Annotated[str, Query(max_length=100)] = ""
) -> list[AddressOut]:
    """Address suggestions for what is being typed: people in the mail the member may read."""
    return inbox_mail_service.find_contacts(db, ctx, q)


def _disposition(filename: str) -> str:
    fallback = "".join(c if " " <= c <= "~" and c not in '"\\' else "_" for c in filename)
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(filename, safe='')}"


@router.get("/messages/{message_id}/attachments/{part}")
def download_attachment(
    message_id: uuid.UUID,
    part: Annotated[str, Path(max_length=50, pattern=r"^\d+(\.\d+)*$")],
    ctx: CurrentOrg,
    db: DbSession,
    open_source: Annotated[SourceOpener, Depends(get_source_opener)],
) -> Response:
    data, filename = inbox_mail_service.download_attachment(db, ctx, message_id, part, open_source)
    return Response(
        content=data,
        media_type="application/octet-stream",  # always saved, never opened by the browser
        headers={
            "Content-Disposition": _disposition(filename),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )
