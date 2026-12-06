"""Phase 5 end-to-end: report email -> collector (Phase 4) -> parse job -> stored reports.

Real PostgreSQL with real commits (tables truncated after each test). Covers the
Phase 5 acceptance criteria: multiple providers, useful diagnostics for invalid
reports, no duplicate analytics, correct tenant/domain linkage, alignment-based DMARC
pass, and preserved raw data.
"""

import threading
import uuid
from pathlib import Path

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.database.models import (
    Attachment,
    AuthResult,
    DmarcRecord,
    DmarcReport,
    EmailIngestion,
    Organization,
    ProcessingJob,
)
from app.database.models.enums import AttachmentStatus, IngestionStatus, JobStatus
from app.ingestion.collector import Collector
from app.ingestion.storage import LocalFileStorage
from app.parser.parsedmarc_adapter import ParsedmarcParser
from app.services import domain_service
from app.services.domain_service import DomainCreated
from app.services.report_processing import JobOutcome, ProcessResult, process_parse_job
from tests.helpers import (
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
FIXTURES = Path(__file__).parent / "fixtures" / "reports"


def fixture(name: str) -> bytes:
    return (FIXTURES / f"{name}.xml").read_bytes()


class Pipeline:
    def __init__(self, sessions: Sessions, tmp_path: Path) -> None:
        self.sessions = sessions
        self.settings = make_settings()
        self.storage = LocalFileStorage(tmp_path)
        self.source = FakeMailSource()
        self.dispatcher = FakeDispatcher()
        self.collector = Collector(
            session_factory=sessions,
            source=self.source,
            storage=self.storage,
            dispatcher=self.dispatcher,
            settings=self.settings,
        )
        self._uid = 0

    def onboard(self, slug: str, domain: str = "acme.example") -> DomainCreated:
        with self.sessions() as db:
            org = Organization(name=slug, slug=slug)
            db.add(org)
            db.flush()
            created = domain_service.add_domain(
                db, organization_id=org.id, raw_domain=domain, settings=self.settings
            )
            verify_domain(
                db,
                organization_id=org.id,
                domain_id=created.domain.id,
                domain_name=created.domain.domain_name,
                reporting_address=created.reporting_address,
                settings=self.settings,
            )
            db.commit()
            return created

    def deliver(
        self, to: DomainCreated, filename: str, content_type: str, data: bytes
    ) -> list[uuid.UUID]:
        """Deliver one report email and run the collector; returns the new job ids."""
        self._uid += 1
        before = set(self.dispatcher.sent)
        self.source.add(
            self._uid,
            build_email(
                delivered_to=[to.reporting_address], attachments=[(filename, content_type, data)]
            ),
        )
        self.collector.poll_once()
        return [j for j in self.dispatcher.sent if j not in before]

    def process(self, job_id: uuid.UUID, **kwargs: object) -> ProcessResult:
        return process_parse_job(
            self.sessions,
            job_id,
            storage=kwargs.pop("storage", self.storage),  # type: ignore[arg-type]
            parser=ParsedmarcParser(),
            settings=self.settings,
            **kwargs,  # type: ignore[arg-type]
        )

    def count(self, model: type) -> int:
        with self.sessions() as db:
            return db.scalar(select(func.count()).select_from(model)) or 0

    def job(self, job_id: uuid.UUID) -> ProcessingJob:
        with self.sessions() as db:
            job = db.get(ProcessingJob, job_id)
            assert job is not None
            return job


@pytest.fixture
def pipeline(session_factory: Sessions, tmp_path: Path) -> Pipeline:
    return Pipeline(session_factory, tmp_path)


def test_reports_from_multiple_providers_are_stored(pipeline: Pipeline) -> None:
    acme = pipeline.onboard("acme")
    jobs = [
        *pipeline.deliver(
            acme, "google.zip", "application/zip", zip_bytes({"r.xml": fixture("google")})
        ),
        *pipeline.deliver(acme, "ms.xml", "text/xml", fixture("microsoft")),
        *pipeline.deliver(acme, "yahoo.xml.gz", "application/gzip", gzip_bytes(fixture("yahoo"))),
        *pipeline.deliver(acme, "rx.xml", "application/xml", fixture("rfc9990")),
    ]
    assert len(jobs) == 4

    results = [pipeline.process(job) for job in jobs]
    assert [r.outcome for r in results] == [JobOutcome.SUCCEEDED] * 4
    assert sum(r.reports_created for r in results) == 4

    with pipeline.sessions() as db:
        reports = db.scalars(select(DmarcReport).order_by(DmarcReport.reporter_org)).all()
        assert {(r.organization_id, r.domain_id) for r in reports} == {
            (acme.domain.organization_id, acme.domain.id)
        }
        assert [r.reporter_org for r in reports] == [
            "Yahoo",
            "google.com",
            "outlook.com",
            "receiver.example",
        ]
        assert all(r.date_begin.utcoffset() is not None for r in reports)
        # Every job and attachment is finished; the raw file stays for audit/retention.
        for job_id in jobs:
            job = db.get(ProcessingJob, job_id)
            assert job is not None and job.status == JobStatus.SUCCEEDED
            attachment = db.get(Attachment, job.attachment_id)
            assert attachment is not None and attachment.status == AttachmentStatus.PARSED
            assert attachment.storage_key and pipeline.storage.read(attachment.storage_key)
    assert pipeline.count(DmarcRecord) == 5
    assert pipeline.count(AuthResult) == 9


def test_dmarc_pass_is_message_weighted_and_alignment_based(pipeline: Pipeline) -> None:
    acme = pipeline.onboard("acme")
    for job in [
        *pipeline.deliver(acme, "g.xml", "text/xml", fixture("google")),
        *pipeline.deliver(acme, "m.xml", "text/xml", fixture("microsoft")),
    ]:
        pipeline.process(job)

    with pipeline.sessions() as db:
        totals = dict(
            db.execute(
                select(
                    DmarcRecord.derived_dmarc_pass, func.sum(DmarcRecord.message_count)
                ).group_by(DmarcRecord.derived_dmarc_pass)
            ).all()
        )
        # Microsoft's 4 messages passed raw SPF but were not aligned -> fail.
        assert totals == {True: 12, False: 3 + 4}
        raw_spf_passes = db.scalar(
            select(func.count())
            .select_from(AuthResult)
            .where(AuthResult.method == "spf", AuthResult.result == "pass")
        )
        assert raw_spf_passes == 2  # stored as reported, but not counted as DMARC pass


def test_same_report_in_another_email_is_not_duplicated(pipeline: Pipeline) -> None:
    acme = pipeline.onboard("acme")
    (first,) = pipeline.deliver(acme, "r.xml", "text/xml", fixture("google"))
    (second,) = pipeline.deliver(
        acme, "r.zip", "application/zip", zip_bytes({"r.xml": fixture("google")})
    )

    assert pipeline.process(first).reports_created == 1
    again = pipeline.process(second)
    assert (again.outcome, again.reports_created, again.duplicates) == (JobOutcome.SUCCEEDED, 0, 1)
    assert pipeline.count(DmarcReport) == 1
    assert pipeline.count(DmarcRecord) == 2  # records not stored twice


def test_replayed_job_is_safe(pipeline: Pipeline) -> None:
    acme = pipeline.onboard("acme")
    (job,) = pipeline.deliver(acme, "r.xml", "text/xml", fixture("google"))
    assert pipeline.process(job).outcome == JobOutcome.SUCCEEDED
    assert pipeline.process(job).outcome == JobOutcome.SKIPPED  # duplicate queue message

    with pipeline.sessions() as db:  # operator re-queues a finished job
        db.execute(update(ProcessingJob).values(status=JobStatus.QUEUED))
        db.commit()
    replay = pipeline.process(job)
    assert (replay.outcome, replay.duplicates) == (JobOutcome.SUCCEEDED, 1)
    assert pipeline.count(DmarcReport) == 1 and pipeline.count(DmarcRecord) == 2


def test_concurrent_workers_cannot_duplicate_a_report(pipeline: Pipeline) -> None:
    acme = pipeline.onboard("acme")
    jobs = [
        *pipeline.deliver(acme, "a.xml", "text/xml", fixture("yahoo")),
        *pipeline.deliver(acme, "b.xml.gz", "application/gzip", gzip_bytes(fixture("yahoo"))),
        *pipeline.deliver(acme, "c.zip", "application/zip", zip_bytes({"c.xml": fixture("yahoo")})),
    ]
    results: list[ProcessResult] = []
    barrier = threading.Barrier(len(jobs) * 2)

    def work(job_id: uuid.UUID) -> None:
        barrier.wait()
        results.append(pipeline.process(job_id))

    # Each job is also delivered twice at the same time (duplicate queue messages).
    threads = [threading.Thread(target=work, args=(j,)) for j in jobs for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    outcomes = sorted(r.outcome for r in results)
    assert outcomes.count(JobOutcome.SUCCEEDED) == 3 and outcomes.count(JobOutcome.SKIPPED) == 3
    assert sum(r.reports_created for r in results) == 1
    assert pipeline.count(DmarcReport) == 1 and pipeline.count(DmarcRecord) == 1


def test_two_tenants_claiming_one_domain_get_nothing(pipeline: Pipeline) -> None:
    """Ambiguous ownership is refused rather than guessed.

    A domain is unique per organization, so two can both verify the same name (for
    example while one is migrating to the other). The shared address carries no
    tenant, so there is nothing left to break the tie: the report is dropped instead
    of being attributed to whichever row the database happened to return first.
    """
    a = pipeline.onboard("tenant-a")
    pipeline.onboard("tenant-b")  # same domain name, different organization

    assert pipeline.deliver(a, "r.xml", "text/xml", fixture("google")) == []
    with pipeline.sessions() as db:
        ingestion = db.scalars(select(EmailIngestion)).one()
    assert ingestion.status == IngestionStatus.UNMATCHED
    assert ingestion.error_code == "unverified_domain"
    assert ingestion.organization_id is None
    assert pipeline.count(DmarcReport) == 0


def test_invalid_report_fails_with_diagnostics(pipeline: Pipeline) -> None:
    acme = pipeline.onboard("acme")
    broken = fixture("google").replace(
        b"<source_ip>192.0.2.10</source_ip>", b"<source_ip>not-an-ip</source_ip>"
    )
    (job_id,) = pipeline.deliver(acme, "r.xml", "text/xml", broken)

    result = pipeline.process(job_id)
    assert (result.outcome, result.error_code) == (JobOutcome.FAILED, "validation_failed")
    job = pipeline.job(job_id)
    assert job.status == JobStatus.FAILED and job.error_code == "validation_failed"
    assert job.last_error and "1 of 2 records could not be parsed" in job.last_error
    with pipeline.sessions() as db:
        attachment = db.get(Attachment, job.attachment_id)
    assert attachment is not None and attachment.status == AttachmentStatus.FAILED
    assert pipeline.count(DmarcReport) == 0  # nothing partial stored
    assert pipeline.process(job_id).outcome == JobOutcome.SKIPPED  # permanent: not retried


def test_report_for_a_foreign_domain_is_rejected(pipeline: Pipeline) -> None:
    """A report naming a domain nobody has verified is dropped before it is stored.

    With one shared reporting address the tenant comes from the report, so this is
    the check that stops a forged report landing in someone else's data.
    """
    acme = pipeline.onboard("acme")
    other = fixture("google").replace(
        b"<domain>acme.example</domain>", b"<domain>victim.example</domain>", 1
    )
    assert pipeline.deliver(acme, "r.xml", "text/xml", other) == []
    with pipeline.sessions() as db:
        ingestion = db.scalars(select(EmailIngestion)).one()
    assert ingestion.status == IngestionStatus.UNMATCHED
    assert ingestion.error_code == "unverified_domain"
    assert ingestion.organization_id is None  # never attributed to acme
    assert pipeline.count(Attachment) == 0 and pipeline.count(DmarcReport) == 0


def test_tampered_or_missing_storage_is_detected(pipeline: Pipeline, tmp_path: Path) -> None:
    acme = pipeline.onboard("acme")
    (tampered,) = pipeline.deliver(acme, "a.xml", "text/xml", fixture("google"))
    (missing,) = pipeline.deliver(acme, "b.xml", "text/xml", fixture("yahoo"))
    with pipeline.sessions() as db:
        key_a = db.get(Attachment, pipeline.job(tampered).attachment_id).storage_key  # type: ignore[union-attr]
        key_b = db.get(Attachment, pipeline.job(missing).attachment_id).storage_key  # type: ignore[union-attr]
    (tmp_path / key_a).write_bytes(fixture("microsoft"))  # type: ignore[operator]
    (tmp_path / key_b).unlink()  # type: ignore[operator]

    assert pipeline.process(tampered).error_code == "storage_corrupt"
    assert pipeline.process(missing).error_code == "storage_missing"


def test_transient_errors_are_retried_then_give_up(pipeline: Pipeline) -> None:
    acme = pipeline.onboard("acme")
    (job_id,) = pipeline.deliver(acme, "r.xml", "text/xml", fixture("google"))

    class FlakyStorage:
        def read(self, key: str) -> bytes:
            raise ConnectionResetError("network share unavailable")

        def save(self, *args: object) -> str:
            raise NotImplementedError

    first = pipeline.process(job_id, storage=FlakyStorage(), max_attempts=2)
    assert first.outcome == JobOutcome.RETRY
    job = pipeline.job(job_id)
    assert (job.status, job.attempts, job.error_code) == (JobStatus.QUEUED, 1, "transient")

    second = pipeline.process(job_id, storage=FlakyStorage(), max_attempts=2)
    assert (second.outcome, second.error_code) == (JobOutcome.FAILED, "retries_exhausted")

    # After the outage an operator can re-queue it and it succeeds.
    with pipeline.sessions() as db:
        db.execute(update(ProcessingJob).values(status=JobStatus.QUEUED))
        db.commit()
    assert pipeline.process(job_id).outcome == JobOutcome.SUCCEEDED


def test_unknown_job_is_skipped(pipeline: Pipeline) -> None:
    assert pipeline.process(uuid.uuid4()).outcome == JobOutcome.SKIPPED


def test_quarantined_attachment_is_never_parsed(pipeline: Pipeline) -> None:
    acme = pipeline.onboard("acme")
    (job_id,) = pipeline.deliver(acme, "r.xml", "text/xml", fixture("google"))
    with pipeline.sessions() as db:
        db.execute(update(Attachment).values(status=AttachmentStatus.QUARANTINED))
        db.commit()
    assert pipeline.process(job_id).error_code == "context_invalid"
    assert pipeline.count(DmarcReport) == 0


def test_raw_pass_flags_match_auth_results(pipeline: Pipeline) -> None:
    acme = pipeline.onboard("acme")
    for name in ("google", "microsoft", "yahoo", "rfc9990"):
        (job_id,) = pipeline.deliver(acme, f"{name}.xml", "text/xml", fixture(name))
        assert pipeline.process(job_id).outcome == JobOutcome.SUCCEEDED
    with pipeline.sessions() as db:
        records = db.scalars(select(DmarcRecord)).all()
        assert records
        for record in records:
            passes = {
                r.method.value
                for r in db.scalars(select(AuthResult).where(AuthResult.record_id == record.id))
                if r.result.value == "pass"
            }
            assert (record.dkim_raw_pass, record.spf_raw_pass) == (
                "dkim" in passes,
                "spf" in passes,
            )
