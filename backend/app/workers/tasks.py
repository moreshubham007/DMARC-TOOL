"""Celery tasks. Each task receives only IDs and re-validates tenant relationships
from the database before doing anything (plan §4.3)."""

import base64
import imaplib
import logging
import uuid

from celery import Task
from sqlalchemy.exc import OperationalError

from app.ai.providers import AiUnavailableError
from app.core.config import get_settings
from app.core.crypto import DecryptionError
from app.core.rate_limit import get_rate_limiter
from app.database.session import get_sessionmaker, session_scope
from app.inbox import sync
from app.inbox.imap_client import ImapAuthError, ImapError, ImapFolderError, open_mailbox
from app.inbox.send import send as send_mail
from app.ingestion.imap_source import ImapMailSource
from app.ingestion.storage import LocalFileStorage
from app.parser.parsedmarc_adapter import ParsedmarcParser
from app.services import (
    ai_service,
    billing_service,
    inbox_mail_service,
    insights_service,
    sender_names,
    support_service,
)
from app.services.dns.resolver import DnsPythonResolver
from app.services.domain_service import domains_due_for_recheck, run_dns_check
from app.services.email import get_email_sender, send_safely
from app.services.errors import NotFoundError, RateLimitedError, ServiceError
from app.services.report_processing import JobOutcome, process_parse_job
from app.services.retention import purge_old_inbox_mail, purge_raw_files
from app.workers.celery_app import (
    FILE_SENT_TASK_NAME,
    MONTHLY_SUMMARIES_TASK_NAME,
    PARSE_TASK_NAME,
    PUSH_FLAGS_TASK_NAME,
    SEND_SCHEDULED_TASK_NAME,
    SUMMARIZE_TASK_NAME,
    SYNC_MAILBOX_TASK_NAME,
    celery_app,
)
from app.workers.jobs import (
    CeleryDispatcher,
    dispatch_jobs,
    jobs_needing_dispatch,
    release_stuck_jobs,
)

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


@celery_app.task(name="app.workers.tasks.name_senders")  # type: ignore[untyped-decorator]
def name_senders() -> int:
    """Reverse-DNS names for new source IPs. Short timeout: an unanswered PTR is common."""
    resolver = DnsPythonResolver(min(get_settings().dns_timeout_seconds, 2.0))
    with session_scope() as db:
        return sender_names.name_pending(db, resolver)


@celery_app.task(name="app.workers.tasks.requeue_undispatched_jobs")  # type: ignore[untyped-decorator]
def requeue_undispatched_jobs() -> int:
    with session_scope() as db:
        release_stuck_jobs(db, max_attempts=MAX_PARSE_ATTEMPTS)
    with session_scope() as db:
        job_ids = jobs_needing_dispatch(db)
    if not job_ids:
        return 0
    sent = dispatch_jobs(get_sessionmaker(), CeleryDispatcher(), job_ids)
    logger.info("Re-dispatched processing jobs", extra={"count": sent})
    return sent


PARSE_RETRY_BACKOFF_SECONDS = (30, 120, 600, 1800)
MAX_PARSE_ATTEMPTS = len(PARSE_RETRY_BACKOFF_SECONDS) + 1


@celery_app.task(  # type: ignore[untyped-decorator]
    name=PARSE_TASK_NAME,
    bind=True,
    max_retries=len(PARSE_RETRY_BACKOFF_SECONDS),
    soft_time_limit=120,  # parser timeout (plan §7.3); prefork pool only, not -P solo
    time_limit=180,
)
def parse_attachment(self: Task, job_id: str) -> str:
    """Parse one stored attachment into reports. Safe to receive more than once."""
    settings = get_settings()
    result = process_parse_job(
        get_sessionmaker(),
        uuid.UUID(job_id),
        storage=LocalFileStorage(settings.storage_dir),
        parser=ParsedmarcParser(),
        settings=settings,
        max_attempts=MAX_PARSE_ATTEMPTS,
    )
    if result.outcome == JobOutcome.RETRY:
        delay = PARSE_RETRY_BACKOFF_SECONDS[
            min(self.request.retries, len(PARSE_RETRY_BACKOFF_SECONDS) - 1)
        ]
        raise self.retry(countdown=delay)
    return result.outcome.value


@celery_app.task(name="app.workers.tasks.read_support_replies")  # type: ignore[untyped-decorator]
def read_support_replies() -> int:
    """Support team email replies -> messages in the customer's chat."""
    s = get_settings()
    if not s.support_imap_host:
        return 0
    source = ImapMailSource(
        host=s.support_imap_host,
        port=s.support_imap_port,
        username=s.support_imap_username,
        password=s.support_imap_password.get_secret_value(),
        folder=s.support_imap_folder,
    )
    added = support_service.read_replies(source, get_sessionmaker())
    if added:
        logger.info("Support replies added", extra={"count": added})
    return added


@celery_app.task(name="app.workers.tasks.remind_overdue_support")  # type: ignore[untyped-decorator]
def remind_overdue_support() -> int:
    if not get_settings().support_email_address:
        return 0
    sender = get_email_sender()
    with session_scope() as db:
        return support_service.send_overdue_reminders(db, lambda e: send_safely(sender, e))


@celery_app.task(name="app.workers.tasks.send_trial_reminders")  # type: ignore[untyped-decorator]
def send_trial_reminders() -> int:
    sender = get_email_sender()
    with session_scope() as db:
        return billing_service.send_trial_reminders(db, lambda e: send_safely(sender, e))


@celery_app.task(name=MONTHLY_SUMMARIES_TASK_NAME)  # type: ignore[untyped-decorator]
def send_monthly_summaries() -> int:
    sender = get_email_sender()
    return insights_service.send_monthly_summaries(
        get_sessionmaker(), lambda e: send_safely(sender, e)
    )


@celery_app.task(name="app.workers.tasks.purge_expired_raw_files")  # type: ignore[untyped-decorator]
def purge_expired_raw_files() -> int:
    settings = get_settings()
    return purge_raw_files(
        get_sessionmaker(),
        LocalFileStorage(settings.storage_dir),
        retention_days=settings.raw_report_retention_days,
    )


@celery_app.task(name="app.workers.tasks.schedule_mailbox_syncs")  # type: ignore[untyped-decorator]
def schedule_mailbox_syncs() -> int:
    """Lease the mailboxes due for a sync and queue one run each (master inbox)."""
    with session_scope() as db:
        account_ids = sync.claim_due_accounts(db)
    for account_id in account_ids:
        sync_mailbox.delay(str(account_id))
    return len(account_ids)


@celery_app.task(name=SYNC_MAILBOX_TASK_NAME)  # type: ignore[untyped-decorator]
def sync_mailbox(account_id: str) -> None:
    sync.sync_account(
        get_sessionmaker(),
        uuid.UUID(account_id),
        open_mailbox,
        history_days=get_settings().inbox_history_days,
        queue_summaries=ai_service.queue_summaries,
    )


@celery_app.task(name=PUSH_FLAGS_TASK_NAME, bind=True, max_retries=3)  # type: ignore[untyped-decorator]
def push_message_flags(self: Task, message_ids: list[str], fields: list[str]) -> None:
    """Copy read or flagged marks set in the inbox to the mailbox."""
    try:
        ids = [uuid.UUID(i) for i in message_ids]
        sync.push_flags(get_sessionmaker(), ids, fields, open_mailbox)
    except (ImapAuthError, ImapFolderError, DecryptionError, ServiceError) as exc:
        # Retrying won't help; the mailbox's own status shows what is wrong.
        logger.info("Could not copy a flag to the mailbox: %s", exc)
    except (ImapError, imaplib.IMAP4.error, OSError) as exc:
        raise self.retry(countdown=60, exc=exc) from exc


@celery_app.task(name=FILE_SENT_TASK_NAME, bind=True, max_retries=5)  # type: ignore[untyped-decorator]
def file_sent(
    self: Task,
    account_id: str,
    message_id: str,
    raw: str,
    original_id: str | None,
    mark: str | None,
) -> None:
    """After mail went out: its copy in Sent, and the answered or forwarded mark on the
    message it answers or forwards, on the mail server."""
    try:
        sync.file_sent(
            get_sessionmaker(),
            uuid.UUID(account_id),
            message_id,
            base64.b64decode(raw),
            open_mailbox,
            original_id=uuid.UUID(original_id) if original_id else None,
            mark=mark,
        )
    except (ImapAuthError, ImapFolderError, DecryptionError, ServiceError) as exc:
        logger.info("Could not file sent mail in the mailbox: %s", exc)
    except (ImapError, imaplib.IMAP4.error, OSError) as exc:
        raise self.retry(countdown=60, exc=exc) from exc


@celery_app.task(name="app.workers.tasks.send_due_scheduled_mail")  # type: ignore[untyped-decorator]
def send_due_scheduled_mail() -> int:
    """Queue the mail members scheduled for now (master inbox)."""
    with session_scope() as db:
        due = inbox_mail_service.due_scheduled(db)
    for scheduled_id in due:
        send_scheduled_mail.delay(str(scheduled_id))
    return len(due)


@celery_app.task(name=SEND_SCHEDULED_TASK_NAME)  # type: ignore[untyped-decorator]
def send_scheduled_mail(scheduled_id: str) -> None:
    inbox_mail_service.send_scheduled(
        get_sessionmaker(),
        uuid.UUID(scheduled_id),
        send=send_mail,
        file=inbox_mail_service.queue_filing,
        limiter=get_rate_limiter(),
    )


@celery_app.task(name=SUMMARIZE_TASK_NAME, bind=True, max_retries=5)  # type: ignore[untyped-decorator]
def summarize_reply(self: Task, message_id: str) -> None:
    """AI summary and label for a new reply (master inbox)."""
    try:
        ai_service.summarize_message(get_sessionmaker(), uuid.UUID(message_id))
    except (AiUnavailableError, RateLimitedError) as exc:
        if self.request.retries >= self.max_retries:
            ai_service.give_up(get_sessionmaker(), uuid.UUID(message_id))
            return
        raise self.retry(countdown=60 * 2**self.request.retries, exc=exc) from exc


@celery_app.task(name="app.workers.tasks.purge_old_inbox_mail")  # type: ignore[untyped-decorator]
def purge_old_inbox_mail_task() -> int:
    return purge_old_inbox_mail(get_sessionmaker(), history_days=get_settings().inbox_history_days)
