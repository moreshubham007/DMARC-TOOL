"""Celery application. Broker: Redis. PostgreSQL stays the source of truth for job state.

Run (from backend/):
    celery -A app.workers.celery_app worker -Q default -l info     # DNS checks, requeue
    celery -A app.workers.celery_app beat -l info                  # schedules

Parse jobs go to the separate `parsing` queue, consumed by the Phase 5 parser worker.
Mailbox syncs (master inbox) go to the `mailsync` queue, so slow mail servers never hold up
the rest. They wait on the network, so that worker runs threads:
    celery -A app.workers.celery_app worker -Q mailsync -P threads -c 8 -l info
"""

from datetime import timedelta
from typing import Any

from celery import Celery
from celery.signals import setup_logging

from app.core.config import get_settings
from app.core.logging import configure_logging

DEFAULT_QUEUE = "default"
PARSE_QUEUE = "parsing"
PARSE_TASK_NAME = "app.workers.tasks.parse_attachment"
MAILSYNC_QUEUE = "mailsync"
SYNC_MAILBOX_TASK_NAME = "app.workers.tasks.sync_mailbox"
PUSH_FLAGS_TASK_NAME = "app.workers.tasks.push_message_flags"
FILE_SENT_TASK_NAME = "app.workers.tasks.file_sent"
SEND_SCHEDULED_TASK_NAME = "app.workers.tasks.send_scheduled_mail"
SUMMARIZE_TASK_NAME = "app.workers.tasks.summarize_reply"
MONTHLY_SUMMARIES_TASK_NAME = "app.workers.tasks.send_monthly_summaries"


@setup_logging.connect  # type: ignore[untyped-decorator]
def _configure_logging(**_: Any) -> None:
    """Use the app's logging (JSON in production) instead of Celery's own set-up."""
    configure_logging(get_settings())


def create_celery() -> Celery:
    settings = get_settings()
    app = Celery("dmarc", broker=str(settings.redis_url), include=["app.workers.tasks"])
    app.conf.update(
        task_serializer="json",
        accept_content=["json"],
        task_ignore_result=True,
        task_acks_late=True,  # a crashed worker's task is redelivered
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        task_default_queue=DEFAULT_QUEUE,
        task_routes={
            PARSE_TASK_NAME: {"queue": PARSE_QUEUE},
            SYNC_MAILBOX_TASK_NAME: {"queue": MAILSYNC_QUEUE},
            PUSH_FLAGS_TASK_NAME: {"queue": MAILSYNC_QUEUE},
            FILE_SENT_TASK_NAME: {"queue": MAILSYNC_QUEUE},
            SEND_SCHEDULED_TASK_NAME: {"queue": MAILSYNC_QUEUE},
            SUMMARIZE_TASK_NAME: {"queue": MAILSYNC_QUEUE},
            MONTHLY_SUMMARIES_TASK_NAME: {"queue": MAILSYNC_QUEUE},  # waits on AI providers
        },
        timezone="UTC",
        broker_connection_retry_on_startup=True,
        beat_schedule={
            "recheck-domain-dns": {
                "task": "app.workers.tasks.schedule_dns_rechecks",
                "schedule": timedelta(minutes=settings.dns_recheck_interval_minutes),
            },
            "name-senders": {
                "task": "app.workers.tasks.name_senders",
                "schedule": timedelta(minutes=1),
            },
            "requeue-undispatched-jobs": {
                "task": "app.workers.tasks.requeue_undispatched_jobs",
                "schedule": timedelta(minutes=5),
            },
            "read-support-replies": {
                "task": "app.workers.tasks.read_support_replies",
                "schedule": timedelta(minutes=1),
            },
            "purge-expired-raw-files": {
                "task": "app.workers.tasks.purge_expired_raw_files",
                "schedule": timedelta(days=1),
            },
            "send-trial-reminders": {
                "task": "app.workers.tasks.send_trial_reminders",
                "schedule": timedelta(hours=1),
            },
            "remind-overdue-support": {
                "task": "app.workers.tasks.remind_overdue_support",
                "schedule": timedelta(minutes=5),
            },
            "schedule-mailbox-syncs": {
                "task": "app.workers.tasks.schedule_mailbox_syncs",
                "schedule": timedelta(minutes=1),
            },
            "send-due-scheduled-mail": {
                "task": "app.workers.tasks.send_due_scheduled_mail",
                "schedule": timedelta(minutes=1),
            },
            "send-monthly-summaries": {
                "task": MONTHLY_SUMMARIES_TASK_NAME,
                "schedule": timedelta(hours=1),
            },
            "purge-old-inbox-mail": {
                "task": "app.workers.tasks.purge_old_inbox_mail",
                "schedule": timedelta(days=1),
            },
        },
    )
    return app


celery_app = create_celery()
