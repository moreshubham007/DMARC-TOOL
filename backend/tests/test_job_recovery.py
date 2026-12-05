"""Phase 8: stuck and failed job recovery, operator retry, and raw file retention."""

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select, update

from app import cli
from app.database.models import Attachment, DmarcReport, ProcessingJob
from app.database.models.enums import AttachmentStatus, JobStatus
from app.services.report_processing import JobOutcome
from app.services.retention import purge_raw_files
from app.workers.jobs import (
    failed_jobs,
    jobs_needing_dispatch,
    release_stuck_jobs,
    retry_failed_jobs,
)
from tests.helpers import FakeDispatcher
from tests.test_cli import _scoped
from tests.test_report_processing import Pipeline, Sessions, fixture

pytestmark = pytest.mark.integration

LATER = datetime.now(UTC) + timedelta(hours=1)


@pytest.fixture
def pipeline(session_factory: Sessions, tmp_path: Path) -> Pipeline:
    return Pipeline(session_factory, tmp_path)


class BrokenStorage:
    def read(self, key: str) -> bytes:
        raise ConnectionResetError("network share unavailable")


def _fail(pipeline: Pipeline, job_id: uuid.UUID) -> None:
    """Make a job fail with retries exhausted (a transient error on its only attempt)."""
    result = pipeline.process(job_id, storage=BrokenStorage(), max_attempts=1)
    assert result.error_code == "retries_exhausted"


def _attachment(pipeline: Pipeline, job_id: uuid.UUID) -> Attachment:
    with pipeline.sessions() as db:
        attachment = db.get(Attachment, pipeline.job(job_id).attachment_id)
        assert attachment is not None
        return attachment


def _age(pipeline: Pipeline, job_id: uuid.UUID, days: int) -> None:
    with pipeline.sessions() as db:
        db.execute(
            update(Attachment)
            .where(Attachment.id == pipeline.job(job_id).attachment_id)
            .values(created_at=datetime.now(UTC) - timedelta(days=days))
        )
        db.commit()


def test_job_whose_worker_died_is_requeued_then_parsed(pipeline: Pipeline) -> None:
    acme = pipeline.onboard("acme")
    (job_id,) = pipeline.deliver(acme, "r.xml", "text/xml", fixture("google"))
    with pipeline.sessions() as db:  # a worker claimed it, then was killed
        db.execute(
            update(ProcessingJob).values(
                status=JobStatus.RUNNING, attempts=1, started_at=datetime.now(UTC)
            )
        )
        db.commit()
    # A redelivered message can't pick it up: only queued jobs are claimed.
    assert pipeline.process(job_id).outcome == JobOutcome.SKIPPED

    with pipeline.sessions() as db:
        assert release_stuck_jobs(db, max_attempts=5) == 0  # still within its time limit
        assert release_stuck_jobs(db, max_attempts=5, now=LATER) == 1
        db.commit()
        assert job_id in jobs_needing_dispatch(db, now=LATER)
    job = pipeline.job(job_id)
    assert (job.status, job.error_code) == (JobStatus.QUEUED, "worker_lost")
    assert pipeline.process(job_id).outcome == JobOutcome.SUCCEEDED


def test_job_that_keeps_killing_the_worker_gives_up(pipeline: Pipeline) -> None:
    acme = pipeline.onboard("acme")
    (job_id,) = pipeline.deliver(acme, "r.xml", "text/xml", fixture("google"))
    with pipeline.sessions() as db:
        db.execute(
            update(ProcessingJob).values(
                status=JobStatus.RUNNING, attempts=5, started_at=datetime.now(UTC)
            )
        )
        release_stuck_jobs(db, max_attempts=5, now=LATER)
        db.commit()
    job = pipeline.job(job_id)
    assert (job.status, job.error_code) == (JobStatus.FAILED, "retries_exhausted")
    assert _attachment(pipeline, job_id).status == AttachmentStatus.FAILED


def test_failed_jobs_are_listed_and_can_be_retried_safely(pipeline: Pipeline) -> None:
    acme = pipeline.onboard("acme")
    (job_id,) = pipeline.deliver(acme, "r.xml", "text/xml", fixture("google"))
    _fail(pipeline, job_id)

    with pipeline.sessions() as db:
        (row,) = failed_jobs(db)
        assert (row.id, row.slug, row.error_code, row.has_file) == (
            job_id,
            "acme",
            "retries_exhausted",
            True,
        )
        with pytest.raises(ValueError):
            retry_failed_jobs(db)  # neither ids nor an error code: refuse to retry everything
        requeued, without_file = retry_failed_jobs(db, error_code="retries_exhausted")
        db.commit()
    assert (requeued, without_file) == ([job_id], 0)
    job = pipeline.job(job_id)
    assert (job.status, job.attempts, job.error_code) == (JobStatus.QUEUED, 0, None)

    assert pipeline.process(job_id).outcome == JobOutcome.SUCCEEDED
    # Retrying again changes nothing: the job is no longer failed, the report stays single.
    with pipeline.sessions() as db:
        assert retry_failed_jobs(db, job_ids=[job_id]) == ([], 0)
    assert pipeline.count(DmarcReport) == 1


def test_cli_retry_dispatches_requeued_jobs(
    pipeline: Pipeline, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    acme = pipeline.onboard("acme")
    (job_id,) = pipeline.deliver(acme, "r.xml", "text/xml", fixture("google"))
    _fail(pipeline, job_id)
    dispatcher = FakeDispatcher()
    monkeypatch.setattr(cli, "session_scope", lambda: _scoped(pipeline.sessions))
    monkeypatch.setattr(cli, "get_sessionmaker", lambda: pipeline.sessions)
    monkeypatch.setattr(cli, "CeleryDispatcher", lambda: dispatcher)

    assert cli.main(["failed-jobs"]) == 0
    assert "retries_exhausted: 1" in capsys.readouterr().out
    assert cli.main(["retry-jobs", str(job_id)]) == 0
    assert "Re-queued 1 failed job(s); 1 sent" in capsys.readouterr().out
    assert dispatcher.sent == [job_id]
    assert pipeline.job(job_id).dispatched_at is not None


def test_expired_raw_files_are_deleted_and_the_rest_kept(
    pipeline: Pipeline, tmp_path: Path
) -> None:
    acme = pipeline.onboard("acme")
    (old,) = pipeline.deliver(acme, "old.xml", "text/xml", fixture("google"))
    (recent,) = pipeline.deliver(acme, "new.xml", "text/xml", fixture("yahoo"))
    (unparsed,) = pipeline.deliver(acme, "wait.xml", "text/xml", fixture("microsoft"))
    for job_id in (old, recent):
        assert pipeline.process(job_id).outcome == JobOutcome.SUCCEEDED
    _age(pipeline, old, days=120)
    _age(pipeline, unparsed, days=120)
    old_key = _attachment(pipeline, old).storage_key
    assert old_key is not None

    assert purge_raw_files(pipeline.sessions, pipeline.storage, retention_days=0) == 0
    assert purge_raw_files(pipeline.sessions, pipeline.storage, retention_days=90) == 1

    assert not (tmp_path / old_key).exists()
    old_row = _attachment(pipeline, old)
    assert old_row.storage_key is None and old_row.sha256  # the row and its hash stay
    assert _attachment(pipeline, recent).storage_key is not None
    assert _attachment(pipeline, unparsed).storage_key is not None  # not parsed yet
    assert pipeline.count(DmarcReport) == 2  # analytics untouched
    # Nothing left to do on the next run.
    assert purge_raw_files(pipeline.sessions, pipeline.storage, retention_days=90) == 0


def test_shared_file_stays_while_a_newer_attachment_uses_it(
    pipeline: Pipeline, tmp_path: Path
) -> None:
    acme = pipeline.onboard("acme")
    (first,) = pipeline.deliver(acme, "r.xml", "text/xml", fixture("google"))
    (again,) = pipeline.deliver(acme, "r.xml", "text/xml", fixture("google"))  # same bytes
    for job_id in (first, again):
        pipeline.process(job_id)
    _age(pipeline, first, days=120)
    key = _attachment(pipeline, again).storage_key
    assert key == _attachment(pipeline, first).storage_key

    assert purge_raw_files(pipeline.sessions, pipeline.storage, retention_days=90) == 0
    assert _attachment(pipeline, first).storage_key is None
    assert (tmp_path / key).exists()  # type: ignore[operator]


def test_job_whose_file_was_deleted_is_not_retried(pipeline: Pipeline) -> None:
    acme = pipeline.onboard("acme")
    (job_id,) = pipeline.deliver(acme, "r.xml", "text/xml", fixture("google"))
    _fail(pipeline, job_id)
    _age(pipeline, job_id, days=120)
    purge_raw_files(pipeline.sessions, pipeline.storage, retention_days=90)

    with pipeline.sessions() as db:
        assert retry_failed_jobs(db, job_ids=[job_id]) == ([], 1)
        assert db.scalar(select(ProcessingJob.status)) == JobStatus.FAILED
