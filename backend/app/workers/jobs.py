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
from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.database.models import Attachment, Organization, ProcessingJob
from app.database.models.enums import AttachmentStatus, JobStatus, JobTaskType
from app.parser.adapter import ParseErrorCode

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


# A parse job is killed after 180 s (Celery time_limit). One still "running" long after
# that lost its worker (crash, OOM, deploy). Celery redelivers the message, but the task
# only claims *queued* jobs, so without this the job would stay running forever.
STUCK_RUNNING_AFTER = timedelta(minutes=30)
WORKER_LOST = "worker_lost"


def release_stuck_jobs(db: Session, *, max_attempts: int, now: datetime | None = None) -> int:
    """Re-queue parse jobs whose worker died; fail them once out of attempts. Returns count.

    Re-queued jobs have dispatched_at cleared, so `jobs_needing_dispatch` sends them again.
    The caller commits.
    """
    now = now or datetime.now(UTC)
    stuck = (
        ProcessingJob.status == JobStatus.RUNNING,
        ProcessingJob.task_type == JobTaskType.PARSE_ATTACHMENT,
        ProcessingJob.started_at < now - STUCK_RUNNING_AFTER,
    )
    # A file that crashes the worker every time must not be retried forever.
    failed = db.scalars(
        update(ProcessingJob)
        .where(*stuck, ProcessingJob.attempts >= max_attempts)
        .values(
            status=JobStatus.FAILED,
            error_code=ParseErrorCode.RETRIES_EXHAUSTED.value,
            last_error="Worker stopped while processing, on every attempt",
            finished_at=now,
        )
        .returning(ProcessingJob.attachment_id)
    ).all()
    if failed:
        db.execute(
            update(Attachment)
            .where(Attachment.id.in_([a for a in failed if a is not None]))
            .values(
                status=AttachmentStatus.FAILED,
                rejection_reason=ParseErrorCode.RETRIES_EXHAUSTED.value,
            )
        )
    requeued = len(
        db.scalars(
            update(ProcessingJob)
            .where(*stuck)
            .values(
                status=JobStatus.QUEUED,
                dispatched_at=None,
                error_code=WORKER_LOST,
                last_error="Worker stopped while processing; re-queued",
            )
            .returning(ProcessingJob.id)
        ).all()
    )
    if failed or requeued:
        logger.warning(
            "Released stuck processing jobs",
            extra={"requeued": requeued, "failed": len(failed)},
        )
    return len(failed) + requeued


def retry_failed_jobs(
    db: Session,
    *,
    job_ids: Sequence[uuid.UUID] = (),
    error_code: str | None = None,
) -> tuple[list[uuid.UUID], int]:
    """Put failed parse jobs back in the queue with fresh attempts. The caller commits.

    Safe to repeat: parsing is idempotent (a report already stored is not stored again).
    Jobs whose raw file was deleted by retention can't be retried and are left alone.
    Returns (re-queued ids, number skipped because the file is gone).
    """
    if not job_ids and error_code is None:
        raise ValueError("give job ids or an error code")
    filters = [
        ProcessingJob.status == JobStatus.FAILED,
        ProcessingJob.task_type == JobTaskType.PARSE_ATTACHMENT,
    ]
    if job_ids:
        filters.append(ProcessingJob.id.in_(job_ids))
    if error_code is not None:
        filters.append(ProcessingJob.error_code == error_code)
    has_file = select(Attachment.id).where(
        Attachment.id == ProcessingJob.attachment_id, Attachment.storage_key.is_not(None)
    )
    requeued = list(
        db.scalars(
            update(ProcessingJob)
            .where(*filters, has_file.exists())
            .values(
                status=JobStatus.QUEUED,
                attempts=0,
                error_code=None,
                last_error=None,
                dispatched_at=None,
                started_at=None,
                finished_at=None,
            )
            .returning(ProcessingJob.id)
        )
    )
    without_file = select(func.count()).select_from(ProcessingJob).where(*filters)
    return requeued, db.scalar(without_file) or 0  # the rest no longer match: now queued


def failed_jobs(db: Session, *, error_code: str | None = None, limit: int = 20) -> list[Any]:
    """Failed parse jobs, newest first, with what an operator needs to diagnose them."""
    query = (
        select(
            ProcessingJob.id,
            ProcessingJob.error_code,
            ProcessingJob.last_error,
            ProcessingJob.attempts,
            ProcessingJob.finished_at,
            Organization.slug,
            Attachment.filename,
            Attachment.storage_key.is_not(None).label("has_file"),
        )
        .join(Organization, Organization.id == ProcessingJob.organization_id)
        .outerjoin(Attachment, Attachment.id == ProcessingJob.attachment_id)
        .where(ProcessingJob.status == JobStatus.FAILED)
        .order_by(ProcessingJob.finished_at.desc().nulls_last())
        .limit(limit)
    )
    if error_code is not None:
        query = query.where(ProcessingJob.error_code == error_code)
    return list(db.execute(query).all())


def failed_job_counts(db: Session) -> list[Any]:
    """(error_code, count) for every failed parse job, most common first."""
    return list(
        db.execute(
            select(ProcessingJob.error_code, func.count())
            .where(ProcessingJob.status == JobStatus.FAILED)
            .group_by(ProcessingJob.error_code)
            .order_by(func.count().desc())
        ).all()
    )
