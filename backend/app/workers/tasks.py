"""Celery tasks. Each task receives only IDs and re-validates tenant relationships
from the database before doing anything (plan §4.3)."""

import logging
import uuid

from sqlalchemy.exc import OperationalError

from app.core.config import get_settings
from app.database.session import get_sessionmaker, session_scope
from app.services.dns.resolver import DnsPythonResolver
from app.services.domain_service import domains_due_for_recheck, run_dns_check
from app.services.errors import NotFoundError
from app.workers.celery_app import celery_app
from app.workers.jobs import CeleryDispatcher, dispatch_jobs, jobs_needing_dispatch

logger = logging.getLogger(__name__)


@celery_app.task(  # type: ignore[untyped-decorator]
    name="app.workers.tasks.dns_check_domain",
    autoretry_for=(OperationalError,),
    retry_backoff=True,
    max_retries=5,
)
def dns_check_domain(organization_id: str, domain_id: str) -> None:
    settings = get_settings()
    resolver = DnsPythonResolver(settings.dns_timeout_seconds)
    try:
        with session_scope() as db:
            summary = run_dns_check(
                db,
                organization_id=uuid.UUID(organization_id),
                domain_id=uuid.UUID(domain_id),
                resolver=resolver,
                settings=settings,
            )
    except NotFoundError:
        # Domain removed, or org/domain pair does not match: never act on it.
        logger.info("DNS check skipped: domain not found for organization")
        return
    logger.info(
        "DNS check done",
        extra={
            "domain_id": domain_id,
            "dmarc": summary.dmarc.status.value,
            "authorization": summary.authorization.status.value,
            "verified": summary.verified,
        },
    )


@celery_app.task(name="app.workers.tasks.schedule_dns_rechecks")  # type: ignore[untyped-decorator]
def schedule_dns_rechecks() -> int:
    with session_scope() as db:
        pairs = domains_due_for_recheck(db)
    for organization_id, domain_id in pairs:
        dns_check_domain.delay(str(organization_id), str(domain_id))
    return len(pairs)


@celery_app.task(name="app.workers.tasks.requeue_undispatched_jobs")  # type: ignore[untyped-decorator]
def requeue_undispatched_jobs() -> int:
    with session_scope() as db:
        job_ids = jobs_needing_dispatch(db)
    if not job_ids:
        return 0
    sent = dispatch_jobs(get_sessionmaker(), CeleryDispatcher(), job_ids)
    logger.info("Re-dispatched processing jobs", extra={"count": sent})
    return sent
