"""Dispatching processing jobs to the queue (transactional-outbox style).

1. The collector inserts ProcessingJob rows (status=queued) in the SAME transaction
   as the ingestion data, and commits.
2. Only then are the jobs sent to Celery; on success `dispatched_at` is set.
3. If sending fails (Redis down, crash in between), the job stays in PostgreSQL with
   dispatched_at = NULL and `requeue_undispatched_jobs` re-sends it later.

The parse task (Phase 5) must therefore be idempotent: it claims a job by moving it
from queued to running atomically and ignores jobs that are no longer queued.
"""

import logging
import uuid
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import Protocol

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.database.models import ProcessingJob
from app.database.models.enums import JobStatus

logger = logging.getLogger(__name__)

# Re-send jobs whose dispatch never succeeded after this grace period...
UNDISPATCHED_GRACE = timedelta(minutes=2)
# ...and jobs that were dispatched but are still queued much later (message lost).
LOST_MESSAGE_AFTER = timedelta(hours=6)


class JobDispatcher(Protocol):
    def dispatch(self, job_id: uuid.UUID) -> None: ...


class CeleryDispatcher:
    def dispatch(self, job_id: uuid.UUID) -> None:
        from app.workers.celery_app import PARSE_QUEUE, PARSE_TASK_NAME, celery_app

        celery_app.send_task(PARSE_TASK_NAME, args=[str(job_id)], queue=PARSE_QUEUE)


def dispatch_jobs(
    session_factory: Callable[[], Session],
    dispatcher: JobDispatcher,
    job_ids: Iterable[uuid.UUID],
) -> int:
    """Send committed jobs to the queue; record which ones were handed over."""
    sent: list[uuid.UUID] = []
    for job_id in job_ids:
        try:
            dispatcher.dispatch(job_id)
            sent.append(job_id)
        except Exception:
            logger.warning(
                "Job dispatch failed; it will be re-sent later", extra={"job_id": str(job_id)}
            )
    if sent:
        with session_factory() as db:
            db.execute(
                update(ProcessingJob)
                .where(ProcessingJob.id.in_(sent))
                .values(dispatched_at=datetime.now(UTC))
            )
            db.commit()
    return len(sent)


def jobs_needing_dispatch(
    db: Session, *, now: datetime | None = None, limit: int = 500
) -> list[uuid.UUID]:
    now = now or datetime.now(UTC)
    rows = db.scalars(
        select(ProcessingJob.id)
        .where(
            ProcessingJob.status == JobStatus.QUEUED,
            or_(
                (ProcessingJob.dispatched_at.is_(None))
                & (ProcessingJob.created_at < now - UNDISPATCHED_GRACE),
                ProcessingJob.dispatched_at < now - LOST_MESSAGE_AFTER,
            ),
        )
        .order_by(ProcessingJob.created_at)
        .limit(limit)
    )
    return list(rows)
