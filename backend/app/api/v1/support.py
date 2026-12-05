"""Support chat.

- `/support/tickets/...`: a signed-in member of an organization opens a request or case
  and writes in it. Each message is emailed to the support team; their email replies
  come back in through the reply mailbox (see app/services/support_service.py).
- `/platform/support/...`: a platform admin lists every request and case, sees which
  are overdue, reads them and closes them.
"""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, status

from app.api.deps import CurrentOrg, DbSession, PlatformAdmin
from app.core.rate_limit import RateLimiter, get_rate_limiter
from app.database.models import SupportTicket
from app.schemas.support import (
    NewMessageRequest,
    NewTicketRequest,
    PlatformSupportTicketDetailOut,
    PlatformSupportTicketOut,
    SupportMessageOut,
    SupportTicketDetailOut,
    SupportTicketOut,
)
from app.services import support_service as support
from app.services.email import EmailSender, get_email_sender, send_safely

router = APIRouter(tags=["support"])

Limiter = Annotated[RateLimiter, Depends(get_rate_limiter)]
Mailer = Annotated[EmailSender, Depends(get_email_sender)]


def _fields(ticket: SupportTicket) -> dict[str, Any]:
    return {
        "id": ticket.id,
        "reference": support.reference(ticket),
        "kind": ticket.kind,
        "topic": ticket.topic,
        "status": ticket.status,
        "created_at": ticket.created_at,
        "updated_at": ticket.updated_at,
        "reply_due_at": ticket.reply_due_at,
        "overdue": support.is_overdue(ticket, datetime.now(UTC)),
    }


def _messages(db: DbSession, ticket: SupportTicket) -> list[SupportMessageOut]:
    return [
        SupportMessageOut(author=m.author, body=m.body, created_at=m.created_at)
        for m in support.messages(db, ticket.id)
    ]


def _detail(db: DbSession, ticket: SupportTicket) -> SupportTicketDetailOut:
    return SupportTicketDetailOut(**_fields(ticket), messages=_messages(db, ticket))


def _notify(
    tasks: BackgroundTasks, mailer: EmailSender, ticket: SupportTicket, body: str, org: str
) -> None:
    email = support.notification_email(ticket, body, org)
    if email is not None:
        tasks.add_task(send_safely, mailer, email)


# --------------------------------------------------------------------------- customers


@router.get("/support/tickets", response_model=list[SupportTicketOut])
def list_my_tickets(ctx: CurrentOrg, db: DbSession) -> list[SupportTicketOut]:
    return [SupportTicketOut(**_fields(t)) for t in support.list_for_user(db, ctx.user)]


@router.post(
    "/support/tickets", status_code=status.HTTP_201_CREATED, response_model=SupportTicketDetailOut
)
def open_ticket(
    body: NewTicketRequest,
    ctx: CurrentOrg,
    db: DbSession,
    limiter: Limiter,
    tasks: BackgroundTasks,
    mailer: Mailer,
) -> SupportTicketDetailOut:
    limiter.hit("support-open", str(ctx.user.id), limit=10, window_seconds=3600)
    ticket = support.open_ticket(
        db,
        user=ctx.user,
        organization_id=ctx.organization.id,
        topic=body.topic,
        body=body.message,
    )
    db.commit()
    _notify(tasks, mailer, ticket, body.message.strip(), ctx.organization.name)
    return _detail(db, ticket)


@router.get("/support/tickets/{ticket_id}", response_model=SupportTicketDetailOut)
def get_my_ticket(ticket_id: uuid.UUID, ctx: CurrentOrg, db: DbSession) -> SupportTicketDetailOut:
    return _detail(db, support.get_for_user(db, ticket_id, ctx.user))


@router.post("/support/tickets/{ticket_id}/messages", response_model=SupportTicketDetailOut)
def add_message(
    ticket_id: uuid.UUID,
    body: NewMessageRequest,
    ctx: CurrentOrg,
    db: DbSession,
    limiter: Limiter,
    tasks: BackgroundTasks,
    mailer: Mailer,
) -> SupportTicketDetailOut:
    limiter.hit("support-message", str(ctx.user.id), limit=60, window_seconds=3600)
    ticket = support.add_customer_message(db, ticket_id, ctx.user, body.message)
    db.commit()
    _notify(tasks, mailer, ticket, body.message.strip(), ctx.organization.name)
    return _detail(db, ticket)


# --------------------------------------------------------------------------- platform admin


def _platform_fields(ticket: SupportTicket, organization_name: str | None) -> dict[str, Any]:
    return _fields(ticket) | {
        "requester_email": ticket.requester_email,
        "organization_name": organization_name,
    }


@router.get("/platform/support/tickets", response_model=list[PlatformSupportTicketOut])
def list_tickets(
    admin: PlatformAdmin, db: DbSession, include_closed: bool = False
) -> list[PlatformSupportTicketOut]:
    return [
        PlatformSupportTicketOut(**_platform_fields(t, name))
        for t, name in support.list_all(db, include_closed=include_closed)
    ]


def _platform_detail(db: DbSession, ticket: SupportTicket) -> PlatformSupportTicketDetailOut:
    return PlatformSupportTicketDetailOut(
        **_platform_fields(ticket, support.organization_name(db, ticket)),
        messages=_messages(db, ticket),
    )


@router.get("/platform/support/tickets/{ticket_id}", response_model=PlatformSupportTicketDetailOut)
def get_ticket(
    ticket_id: uuid.UUID, admin: PlatformAdmin, db: DbSession
) -> PlatformSupportTicketDetailOut:
    return _platform_detail(db, support.get(db, ticket_id))


@router.post(
    "/platform/support/tickets/{ticket_id}/close", response_model=PlatformSupportTicketDetailOut
)
def close_ticket(
    ticket_id: uuid.UUID, admin: PlatformAdmin, db: DbSession
) -> PlatformSupportTicketDetailOut:
    ticket = support.close(db, ticket_id, actor=admin)
    db.commit()
    return _platform_detail(db, ticket)
