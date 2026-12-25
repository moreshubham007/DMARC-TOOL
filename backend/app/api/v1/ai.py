"""AI explanations of DMARC data, and questions about it (app/services/insights_service.py).

Every member can read the saved explanations; asking for a new one, or asking a question,
needs ai:use, because it counts toward the organization's AI allowance. An answer can take
tens of seconds: nginx gives /api/v1/ai/ a longer read timeout.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import DbSession, require
from app.api.v1.organizations import AiClients, Limiter
from app.schemas.ai import AiStatusOut, AskOut, AskRequest, ExplanationOut
from app.services import ai_service, insights_service
from app.services.org_service import OrgContext
from app.services.permissions import Permission

router = APIRouter(prefix="/ai", tags=["ai"])

Reader = Annotated[OrgContext, Depends(require(Permission.REPORTS_VIEW))]
Asker = Annotated[OrgContext, Depends(require(Permission.AI_USE))]


@router.get("/status", response_model=AiStatusOut)
def ai_status(ctx: Reader, db: DbSession) -> AiStatusOut:
    return AiStatusOut(insights=ai_service.insights_on(db, ctx.organization.id))


@router.get("/explanations/domains/{domain_id}", response_model=ExplanationOut | None)
def get_domain_explanation(
    domain_id: uuid.UUID, ctx: Reader, db: DbSession
) -> ExplanationOut | None:
    return insights_service.get_domain_explanation(db, ctx.organization.id, domain_id)


@router.post("/explanations/domains/{domain_id}", response_model=ExplanationOut)
def explain_domain(
    domain_id: uuid.UUID, ctx: Asker, db: DbSession, limiter: Limiter, clients: AiClients
) -> ExplanationOut:
    """Explain the domain's last 30 days, replacing its saved explanation."""
    explanation = insights_service.explain_domain(
        db, ctx, domain_id, make_client=clients, limiter=limiter
    )
    db.commit()
    return explanation


@router.get("/explanations/sources/{ip}", response_model=ExplanationOut | None)
def get_source_explanation(ip: str, ctx: Reader, db: DbSession) -> ExplanationOut | None:
    return insights_service.get_source_explanation(db, ctx.organization.id, ip)


@router.post("/explanations/sources/{ip}", response_model=ExplanationOut)
def explain_source(
    ip: str, ctx: Asker, db: DbSession, limiter: Limiter, clients: AiClients
) -> ExplanationOut:
    """Explain what the IP sent as the organization's domains in the last 30 days."""
    explanation = insights_service.explain_source(db, ctx, ip, make_client=clients, limiter=limiter)
    db.commit()
    return explanation


@router.post("/ask", response_model=AskOut)
def ask(
    body: AskRequest, ctx: Asker, db: DbSession, limiter: Limiter, clients: AiClients
) -> AskOut:
    """Answer the conversation's last question from the organization's data."""
    answer = insights_service.ask(db, ctx, body.messages, make_client=clients, limiter=limiter)
    return AskOut(answer=answer)
