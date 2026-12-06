"""Prometheus metrics (Phase 8, plan §15 "Monitoring").

Two kinds:
- HTTP request counters and latency, updated by the API's request middleware.
- Pipeline state read from PostgreSQL and Redis at scrape time (mailbox polls, ingestion,
  attachments, jobs, queue depth, DNS check failures). Every API process reports the same
  shared state, and nothing is lost when a worker restarts.

Served at GET /api/v1/metrics for Prometheus on the internal network; Nginx blocks it.
"""

import logging
import os
import time
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import redis
from prometheus_client import (
    CollectorRegistry,
    Counter,
    Histogram,
    PlatformCollector,
    ProcessCollector,
    generate_latest,
    multiprocess,
)
from prometheus_client.core import GaugeMetricFamily, Metric
from prometheus_client.registry import Collector
from sqlalchemy import func, select

from app.core.config import get_settings
from app.database.models import (
    Attachment,
    DmarcReport,
    DnsCheck,
    EmailIngestion,
    MailboxAccount,
    ProcessingJob,
)
from app.database.models.enums import DnsCheckStatus, JobStatus
from app.database.session import get_sessionmaker

logger = logging.getLogger(__name__)

REGISTRY = CollectorRegistry()
ProcessCollector(registry=REGISTRY)
PlatformCollector(registry=REGISTRY)

HTTP_REQUESTS = Counter(
    "dmarc_http_requests",
    "API requests by method, route template and status code.",
    ["method", "route", "status"],
    registry=REGISTRY,
)
HTTP_DURATION = Histogram(
    "dmarc_http_request_duration_seconds",
    "API request duration by method and route template.",
    ["method", "route"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
    registry=REGISTRY,
)

CELERY_QUEUES = ("default", "parsing")
DNS_FAILURE_WINDOW = timedelta(hours=24)


def _timestamp(value: datetime | None) -> float:
    return value.timestamp() if value else 0.0


def _counts(
    name: str, documentation: str, labels: list[str], rows: Sequence[Sequence[Any]]
) -> GaugeMetricFamily:
    """One gauge from GROUP BY rows: label values first, the count last."""
    family = GaugeMetricFamily(name, documentation, labels=labels)
    for row in rows:
        family.add_metric([str(value) for value in row[:-1]], row[-1])
    return family


class PipelineCollector(Collector):
    def collect(self) -> Iterator[Metric]:
        up = GaugeMetricFamily(
            "dmarc_dependency_up",
            "1 if the dependency answered this scrape.",
            labels=["dependency"],
        )
        try:
            yield from self._database()
            up.add_metric(["database"], 1)
        except Exception as exc:
            logger.warning("Metrics: database query failed: %s", type(exc).__name__)
            up.add_metric(["database"], 0)
        try:
            yield from self._queues()
            up.add_metric(["redis"], 1)
        except Exception as exc:
            logger.warning("Metrics: Redis query failed: %s", type(exc).__name__)
            up.add_metric(["redis"], 0)
        yield up

    def _database(self) -> Iterator[Metric]:
        # Collected into lists first so a failure halfway yields nothing partial.
        with get_sessionmaker()() as db:
            mailboxes = db.execute(
                select(
                    MailboxAccount.name,
                    MailboxAccount.last_polled_at,
                    MailboxAccount.last_successful_poll_at,
                )
            ).all()
            ingestions = db.execute(
                select(EmailIngestion.status, func.count()).group_by(EmailIngestion.status)
            ).all()
            attachments = db.execute(
                select(Attachment.status, func.count()).group_by(Attachment.status)
            ).all()
            jobs = db.execute(
                select(ProcessingJob.task_type, ProcessingJob.status, func.count()).group_by(
                    ProcessingJob.task_type, ProcessingJob.status
                )
            ).all()
            oldest_queued = db.scalar(
                select(func.min(ProcessingJob.created_at)).where(
                    ProcessingJob.status == JobStatus.QUEUED
                )
            )
            reports = db.scalar(select(func.count()).select_from(DmarcReport)) or 0
            since = datetime.now(UTC) - DNS_FAILURE_WINDOW
            dns_failures = db.execute(
                select(DnsCheck.status, func.count())
                .where(DnsCheck.checked_at >= since, DnsCheck.status != DnsCheckStatus.VALID)
                .group_by(DnsCheck.status)
            ).all()

        last_poll = GaugeMetricFamily(
            "dmarc_mailbox_last_poll_timestamp_seconds",
            "When the collector last polled the mailbox (0 = never).",
            labels=["mailbox"],
        )
        last_ok = GaugeMetricFamily(
            "dmarc_mailbox_last_successful_poll_timestamp_seconds",
            "When the collector last polled the mailbox successfully (0 = never).",
            labels=["mailbox"],
        )
        for name, polled, succeeded in mailboxes:
            last_poll.add_metric([name], _timestamp(polled))
            last_ok.add_metric([name], _timestamp(succeeded))
        yield last_poll
        yield last_ok

        yield _counts(
            "dmarc_email_ingestions", "Received report emails by status.", ["status"], ingestions
        )
        yield _counts("dmarc_attachments", "Report attachments by status.", ["status"], attachments)
        yield _counts(
            "dmarc_processing_jobs",
            "Processing jobs by task type and status.",
            ["task_type", "status"],
            jobs,
        )

        age = time.time() - oldest_queued.timestamp() if oldest_queued else 0.0
        yield GaugeMetricFamily(
            "dmarc_processing_job_oldest_queued_age_seconds",
            "Age of the oldest job still queued (0 = none queued).",
            value=max(age, 0.0),
        )
        yield GaugeMetricFamily("dmarc_reports", "Stored DMARC aggregate reports.", value=reports)

        yield _counts(
            "dmarc_dns_check_failures",
            "DNS checks in the last 24 hours that did not find a valid record, by status.",
            ["status"],
            dns_failures,
        )

    def _queues(self) -> Iterator[Metric]:
        client = redis.Redis.from_url(
            str(get_settings().redis_url), socket_connect_timeout=2, socket_timeout=2
        )
        try:
            lengths = [(q, client.llen(q)) for q in CELERY_QUEUES]
        finally:
            client.close()
        g = GaugeMetricFamily(
            "dmarc_queue_length", "Tasks waiting in each Celery queue.", labels=["queue"]
        )
        for queue, length in lengths:
            g.add_metric([queue], float(length))
        yield g


PIPELINE = PipelineCollector()
REGISTRY.register(PIPELINE)


def render() -> bytes:
    # With several API worker processes (WEB_CONCURRENCY), each keeps its own HTTP counters
    # in files under PROMETHEUS_MULTIPROC_DIR; a scrape reaching any one worker sums them.
    if os.environ.get("PROMETHEUS_MULTIPROC_DIR"):
        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry)  # type: ignore[no-untyped-call]
        registry.register(PIPELINE)
        return generate_latest(registry)
    return generate_latest(REGISTRY)
