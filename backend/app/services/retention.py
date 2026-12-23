"""Raw report file retention (plan §3.8: raw attachment retention is configurable).

Raw attachments are kept RAW_REPORT_RETENTION_DAYS (0 = forever) for troubleshooting and
re-parsing, then deleted. What is kept for good: the parsed reports and records (the
analytics), and each attachment's row with its SHA-256, size and status, so a deleted file
is still accounted for. Full emails are never stored (only their attachments).

Files not parsed yet, or with a job queued or running, are never deleted.

Mail copied from connected mailboxes (the master inbox) is kept INBOX_HISTORY_DAYS.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import CursorResult, delete, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.database.models import Attachment, InboxAccount, InboxMessage, ProcessingJob
from app.database.models.enums import AttachmentStatus, JobStatus
from app.ingestion.storage import AttachmentStorage

logger = logging.getLogger(__name__)

BATCH = 500


def purge_raw_files(
    sessions: sessionmaker[Session],
    storage: AttachmentStorage,
    *,
    retention_days: int,
    now: datetime | None = None,
) -> int:
    """Delete raw files older than the retention period. Returns the number of files deleted."""
    if retention_days <= 0:
        return 0
    cutoff = (now or datetime.now(UTC)) - timedelta(days=retention_days)
    in_flight = select(ProcessingJob.id).where(
        ProcessingJob.attachment_id == Attachment.id,
        ProcessingJob.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]),
    )
    deleted = 0
    while True:
        with sessions() as db:
            rows = db.execute(
                select(Attachment.id, Attachment.storage_key)
                .where(
                    Attachment.storage_key.is_not(None),
                    Attachment.created_at < cutoff,
                    Attachment.status != AttachmentStatus.ACCEPTED,  # not parsed yet
                    ~in_flight.exists(),
                )
                .limit(BATCH)
                .with_for_update(skip_locked=True)
            ).all()
            if not rows:
                break
            db.execute(
                update(Attachment)
                .where(Attachment.id.in_([row.id for row in rows]))
                .values(storage_key=None)
            )
            db.commit()  # rows first: a crash below leaves an unreferenced file, never a
            # row pointing at a missing one.

            # Keys are content-addressed per organization: a newer attachment with the same
            # content shares the file, which then stays.
            # shortcut: a same-content attachment saved between the check and the delete
            # would lose its file (it then fails as storage_missing); fine while one
            # beat task runs this daily.
            for key in {row.storage_key for row in rows}:
                if db.scalar(select(Attachment.id).where(Attachment.storage_key == key).limit(1)):
                    continue
                try:
                    storage.delete(key)
                    deleted += 1
                except OSError:
                    logger.warning("Could not delete an expired raw file", exc_info=True)
    if deleted:
        logger.info(
            "Deleted expired raw report files",
            extra={"files": deleted, "retention_days": retention_days},
        )
    return deleted


def purge_old_inbox_mail(
    sessions: sessionmaker[Session], *, history_days: int, now: datetime | None = None
) -> int:
    """Delete copied mail older than the inbox history. Returns the number of messages."""
    cutoff = (now or datetime.now(UTC)) - timedelta(days=history_days)
    with sessions() as db:
        account_ids = list(db.scalars(select(InboxAccount.id)))
    deleted = 0
    for account_id in account_ids:  # one mailbox at a time, along (account_id, received_at)
        with sessions() as db:
            result = db.execute(
                delete(InboxMessage).where(
                    InboxMessage.account_id == account_id, InboxMessage.received_at < cutoff
                )
            )
            db.commit()
        deleted += cast("CursorResult[Any]", result).rowcount
    if deleted:
        logger.info("Deleted old inbox mail", extra={"messages": deleted, "days": history_days})
    return deleted
