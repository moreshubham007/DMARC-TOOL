"""Phase 4 collector end-to-end against PostgreSQL (real commits; tables truncated after).

Covers the Phase 4 acceptance criteria:
- one central mailbox serves multiple domains
- correct recipient -> correct tenant/domain
- unknown recipients are quarantined safely
- duplicate delivery does not create duplicate ingestion
- a crash/restart does not lose durable state (message is only marked after commit)
- malicious / oversized attachments are rejected safely
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.database.models import (
    Attachment,
    EmailIngestion,
    MailboxAccount,
    Organization,
    ProcessingJob,
)
from app.database.models.enums import (
    AttachmentStatus,
    IngestionStatus,
    JobStatus,
    MailboxStatus,
)
from app.ingestion.collector import Collector, Outcome
from app.ingestion.storage import LocalFileStorage
from app.services import domain_service
from app.services.domain_service import DomainCreated
from app.workers.jobs import jobs_needing_dispatch
from tests.helpers import (
    REPORT_XML,
    FakeDispatcher,
    FakeMailSource,
    build_email,
    gzip_bytes,
    make_settings,
    verify_domain,
    zip_bytes,
)

pytestmark = pytest.mark.integration

Sessions = sessionmaker[Session]


def _onboard(
    sessions: Sessions, settings: Settings, slug: str, domain: str, *, verify: bool = True
) -> DomainCreated:
    with sessions() as db:
        org = Organization(name=slug, slug=slug)
        db.add(org)
        db.flush()
        created = domain_service.add_domain(
            db, organization_id=org.id, raw_domain=domain, settings=settings
        )
        if verify:
            verify_domain(
                db,
                organization_id=org.id,
                domain_id=created.domain.id,
                domain_name=created.domain.domain_name,
                reporting_address=created.reporting_address,
                settings=settings,
            )
        db.commit()
        return created


class Harness:
    def __init__(self, sessions: Sessions, tmp_path: Path, **overrides: object) -> None:
        self.sessions = sessions
        self.settings = make_settings(**overrides)
        self.source = FakeMailSource()
        self.dispatcher = FakeDispatcher()
        self.storage = LocalFileStorage(tmp_path)
        self.collector = Collector(
            session_factory=sessions,
            source=self.source,
            storage=self.storage,
            dispatcher=self.dispatcher,
            settings=self.settings,
        )

    def onboard(self, slug: str, domain: str) -> DomainCreated:
        return _onboard(self.sessions, self.settings, slug, domain)

    def ingestions(self) -> list[EmailIngestion]:
        with self.sessions() as db:
            return list(db.scalars(select(EmailIngestion).order_by(EmailIngestion.imap_uid)))

    def count(self, model: type) -> int:
        with self.sessions() as db:
            return db.scalar(select(func.count()).select_from(model)) or 0


@pytest.fixture
def harness(session_factory: Sessions, tmp_path: Path) -> Harness:
    return Harness(session_factory, tmp_path)


def test_routes_reports_from_one_mailbox_to_the_right_tenants(harness: Harness) -> None:
    """Both customers send to the SAME address; the report's domain picks the tenant."""
    a = harness.onboard("tenant-a", "a.example")
    b = harness.onboard("tenant-b", "b.example")
    shared = a.reporting_address
    assert shared == b.reporting_address  # one address for every customer
    harness.source.add(1, build_email(delivered_to=[shared]))
    harness.source.add(
        2,
        build_email(
            delivered_to=[shared],
            attachments=[
                (
                    "r.zip",
                    "application/zip",
                    zip_bytes({"r.xml": REPORT_XML.replace(b"a.example", b"b.example")}),
                )
            ],
        ),
    )

    counts = harness.collector.poll_once()

    assert counts == {Outcome.EXTRACTED: 2}
    first, second = harness.ingestions()
    assert (first.organization_id, first.reporting_endpoint_id) == (
        a.domain.organization_id,
        a.endpoint.id,
    )
    assert (second.organization_id, second.reporting_endpoint_id) == (
        b.domain.organization_id,
        b.endpoint.id,
    )
    assert first.status == second.status == IngestionStatus.EXTRACTED

    with harness.sessions() as db:
        attachments = db.scalars(select(Attachment)).all()
        jobs = db.scalars(select(ProcessingJob)).all()
        mailbox = db.scalars(select(MailboxAccount)).one()
    assert {att.status for att in attachments} == {AttachmentStatus.ACCEPTED}
    assert {att.organization_id for att in attachments} == {
        a.domain.organization_id,
        b.domain.organization_id,
    }
    for att in attachments:
        assert att.storage_key and harness.storage.read(att.storage_key)
    assert len(jobs) == 2 and all(j.status == JobStatus.QUEUED and j.dispatched_at for j in jobs)
    assert sorted(harness.dispatcher.sent) == sorted(j.id for j in jobs)
    assert harness.source.processed == {1, 2}
    assert mailbox.status == MailboxStatus.ACTIVE and mailbox.last_successful_poll_at
    assert mailbox.credential_ref == "setting:IMAP_PASSWORD"  # reference only, no secret


def test_mail_to_another_domain_is_unmatched_without_extraction(harness: Harness) -> None:
    """Only our own reporting domain is accepted; anything else never reaches a parser."""
    harness.onboard("tenant-a", "a.example")
    harness.source.add(1, build_email(delivered_to=["reports@someone-else.example"]))

    assert harness.collector.poll_once() == {Outcome.UNMATCHED: 1}
    (ingestion,) = harness.ingestions()
    assert ingestion.status == IngestionStatus.UNMATCHED
    assert ingestion.error_code == "unknown_recipient"
    assert ingestion.organization_id is None
    assert harness.count(Attachment) == 0 and harness.count(ProcessingJob) == 0
    assert harness.source.processed == {1}


def test_report_for_an_unverified_domain_is_unmatched(harness: Harness) -> None:
    """A domain that has not proved DNS ownership cannot receive reports.

    This is what replaces the per-domain token: the address no longer carries the
    tenant, so ownership of the domain named in the report is what authorizes it.
    """
    harness.onboard("tenant-a", "a.example")
    pending = _onboard(harness.sessions, harness.settings, "tenant-c", "c.example", verify=False)
    harness.source.add(
        1,
        build_email(
            delivered_to=[pending.reporting_address],
            attachments=[
                ("r.xml", "text/xml", REPORT_XML.replace(b"a.example", b"c.example")),
            ],
        ),
    )

    assert harness.collector.poll_once() == {Outcome.UNMATCHED: 1}
    (ingestion,) = harness.ingestions()
    assert (ingestion.status, ingestion.error_code) == (
        IngestionStatus.UNMATCHED,
        "unverified_domain",
    )
    assert ingestion.organization_id is None
    assert harness.count(Attachment) == 0


def test_to_header_and_forged_delivery_headers_are_not_trusted(harness: Harness) -> None:
    a = harness.onboard("tenant-a", "a.example")
    harness.source.add(1, build_email(to=a.reporting_address))  # no delivery header
    # Sender-forged Delivered-To sits *below* the provider's top-most one, so the
    # top-most (a foreign domain) is the one used and the mail is refused.
    harness.source.add(
        2, build_email(delivered_to=["reports@someone-else.example", a.reporting_address])
    )

    harness.collector.poll_once()

    first, second = harness.ingestions()
    assert (first.status, first.error_code) == (IngestionStatus.UNMATCHED, "no_trusted_recipient")
    assert (second.status, second.error_code) == (IngestionStatus.UNMATCHED, "unknown_recipient")
    assert harness.count(Attachment) == 0


def test_rotation_requires_reverification_before_reports_resume(harness: Harness) -> None:
    """Rotation sends the domain back to PENDING, so reports stop until it reverifies.

    The address itself is shared and unchanged by rotation; what gates ingestion now
    is the domain's verified state.
    """
    a = harness.onboard("tenant-a", "a.example")
    with harness.sessions() as db:
        rotated = domain_service.rotate_reporting_endpoint(
            db,
            organization_id=a.domain.organization_id,
            domain_id=a.domain.id,
            settings=harness.settings,
        )
        db.commit()
    assert rotated.reporting_address == a.reporting_address  # same shared address
    harness.source.add(1, build_email(delivered_to=[a.reporting_address]))

    assert harness.collector.poll_once() == {Outcome.UNMATCHED: 1}
    (ingestion,) = harness.ingestions()
    assert ingestion.error_code == "unverified_domain"


def test_repolling_the_same_message_does_not_duplicate(harness: Harness) -> None:
    a = harness.onboard("tenant-a", "a.example")
    harness.source.add(1, build_email(delivered_to=[a.reporting_address]))
    harness.source.fail_mark = True  # committed, but the IMAP flag update is lost

    assert harness.collector.poll_once() == {Outcome.EXTRACTED: 1}
    assert harness.source.processed == set()

    harness.source.fail_mark = False
    assert harness.collector.poll_once() == {Outcome.ALREADY_DONE: 1}
    assert harness.source.processed == {1}
    assert harness.count(EmailIngestion) == 1
    assert harness.count(Attachment) == 1
    assert harness.count(ProcessingJob) == 1


def test_duplicate_delivery_with_same_message_id(harness: Harness) -> None:
    a = harness.onboard("tenant-a", "a.example")
    raw = build_email(delivered_to=[a.reporting_address], message_id="<same@reporter.example>")
    harness.source.add(1, raw)
    harness.source.add(2, raw)  # delivered twice -> different UID

    assert harness.collector.poll_once() == {Outcome.EXTRACTED: 1, Outcome.DUPLICATE: 1}
    assert harness.count(Attachment) == 1 and harness.count(ProcessingJob) == 1


def test_malicious_attachments_are_quarantined(harness: Harness) -> None:
    a = harness.onboard("tenant-a", "a.example")
    evil_zip = zip_bytes({"../../evil.xml": REPORT_XML})
    xxe = b'<!DOCTYPE feedback [<!ENTITY x SYSTEM "file:///etc/passwd">]><feedback>&x;</feedback>'
    harness.source.add(
        1,
        build_email(
            delivered_to=[a.reporting_address],
            attachments=[
                ("evil.zip", "application/zip", evil_zip),
                ("xxe.xml.gz", "application/gzip", gzip_bytes(xxe)),
                ("run.exe", "application/octet-stream", b"MZ\x90\x00"),
            ],
        ),
    )

    assert harness.collector.poll_once() == {Outcome.QUARANTINED: 1}
    (ingestion,) = harness.ingestions()
    assert ingestion.status == IngestionStatus.QUARANTINED
    # None of these attachments can be read, so no report domain and no tenant. The
    # reason is recorded on the email because attachments require an organization_id;
    # a hostile email is still visible here rather than filed as "unverified_domain".
    assert ingestion.error_code == "unsafe_attachment:zip_path_traversal"
    assert ingestion.organization_id is None
    assert harness.count(Attachment) == 0  # cannot be stored without a tenant
    assert harness.count(ProcessingJob) == 0
    assert harness.source.processed == {1}


def test_oversized_email_rejected_before_download(
    session_factory: Sessions, tmp_path: Path
) -> None:
    harness = Harness(session_factory, tmp_path, max_email_size_mb=1)
    a = harness.onboard("tenant-a", "a.example")
    big = b"<feedback>" + b"A" * 1_200_000 + b"</feedback>"
    harness.source.add(
        1, build_email(delivered_to=[a.reporting_address], attachments=[("r.xml", "text/xml", big)])
    )

    assert harness.collector.poll_once() == {Outcome.REJECTED: 1}
    (ingestion,) = harness.ingestions()
    assert ingestion.error_code == "email_too_large"
    assert harness.source.fetched == []  # never downloaded


def test_processing_errors_retry_then_fail(session_factory: Sessions, tmp_path: Path) -> None:
    harness = Harness(session_factory, tmp_path, max_ingestion_attempts=2)
    a = harness.onboard("tenant-a", "a.example")
    harness.source.add(1, build_email(delivered_to=[a.reporting_address]))

    def broken_save(*args: object) -> str:
        raise RuntimeError("disk full")

    harness.storage.save = broken_save  # type: ignore[method-assign]

    assert harness.collector.poll_once() == {Outcome.RETRY: 1}
    (ingestion,) = harness.ingestions()
    assert (ingestion.status, ingestion.attempts) == (IngestionStatus.RECEIVED, 1)
    assert harness.source.processed == set()  # left on the server for retry
    assert harness.count(Attachment) == 0  # the failed transaction was rolled back

    assert harness.collector.poll_once() == {Outcome.FAILED: 1}
    (ingestion,) = harness.ingestions()
    assert (ingestion.status, ingestion.attempts) == (IngestionStatus.FAILED, 2)
    assert harness.source.processed == {1}


def test_mailbox_outage_aborts_poll_without_consuming_attempts(harness: Harness) -> None:
    a = harness.onboard("tenant-a", "a.example")
    harness.source.add(1, build_email(delivered_to=[a.reporting_address]))
    harness.source.fail_fetch_with = OSError("connection reset")

    with pytest.raises(OSError):
        harness.collector.poll_once()
    assert harness.source.closed == 1
    assert harness.source.processed == set()
    assert harness.count(EmailIngestion) == 0  # claim rolled back with the transaction

    harness.source.fail_fetch_with = None  # "restart"
    assert harness.collector.poll_once() == {Outcome.EXTRACTED: 1}
    (ingestion,) = harness.ingestions()
    assert ingestion.attempts == 1


def test_failed_dispatch_leaves_job_for_requeue(harness: Harness) -> None:
    a = harness.onboard("tenant-a", "a.example")
    harness.source.add(1, build_email(delivered_to=[a.reporting_address]))
    harness.dispatcher.fail = True

    assert harness.collector.poll_once() == {Outcome.EXTRACTED: 1}
    assert harness.source.processed == {1}  # ingestion itself succeeded
    with harness.sessions() as db:
        job = db.scalars(select(ProcessingJob)).one()
        assert job.dispatched_at is None and job.status == JobStatus.QUEUED
        assert jobs_needing_dispatch(db) == []  # within grace period
        later = datetime.now(UTC) + timedelta(minutes=5)
        assert jobs_needing_dispatch(db, now=later) == [job.id]
