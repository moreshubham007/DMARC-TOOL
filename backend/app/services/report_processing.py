"""Process a parse job: stored attachment -> validated, normalized, deduplicated reports.

An attachment holds DMARC aggregate reports (XML) or SMTP TLS reports (TLS-RPT JSON);
each document goes to its own parser and table, under the same guarantees.

Guarantees (plan §5.4, §8, Phase 5):
- Idempotent / replay-safe: a job is claimed with an atomic queued->running update; a
  duplicate or late queue message for the same job does nothing.
- Tenant-safe: the job only carries an ID. The attachment -> email -> endpoint -> domain
  chain is re-read and must belong to the job's organization.
- Deduplicated in the database: each report is inserted with ON CONFLICT DO NOTHING on
  the report identity, so concurrent workers or a report delivered twice in different
  emails cannot create duplicates.
- Transactional: a report and all its records / auth results commit together.
- Classified failures: permanent errors are recorded with an error code and never
  retried; transient errors (database/disk) are retried up to a limit.
"""

import hashlib
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.database.models import (
    Attachment,
    AuthResult,
    DmarcRecord,
    DmarcReport,
    Domain,
    EmailIngestion,
    ProcessingJob,
    ReportingEndpoint,
    SenderName,
    TlsReport,
)
from app.database.models.enums import (
    AttachmentStatus,
    AuthMethod,
    AuthResultValue,
    JobStatus,
    JobTaskType,
)
from app.ingestion.safety import (
    AttachmentRejected,
    SafetyLimits,
    extract_report_documents,
    is_tls_report,
)
from app.ingestion.storage import AttachmentStorage
from app.parser.adapter import ParseErrorCode, ReportParseError, ReportParser
from app.parser.schemas import NormalizedRecord, NormalizedReport
from app.parser.tls_report import NormalizedTlsReport, parse_tls_report
from app.parser.validator import validate_report

logger = logging.getLogger(__name__)

TRANSIENT_ERRORS: tuple[type[BaseException], ...] = (OperationalError, OSError)
_PARSEABLE = frozenset(
    {AttachmentStatus.ACCEPTED, AttachmentStatus.PARSED, AttachmentStatus.FAILED}
)


class JobOutcome(StrEnum):
    SUCCEEDED = "succeeded"
    SKIPPED = "skipped"  # not queued (already done / running elsewhere / unknown)
    RETRY = "retry"  # transient failure; job is queued again
    FAILED = "failed"  # permanent failure; recorded on the job


@dataclass(frozen=True)
class ProcessResult:
    outcome: JobOutcome
    reports_created: int = 0
    duplicates: int = 0
    error_code: str | None = None


@dataclass(frozen=True)
class _Context:
    organization_id: uuid.UUID
    domain_id: uuid.UUID
    domain_name: str
    attachment_id: uuid.UUID
    storage_key: str
    sha256: str


def _now() -> datetime:
    return datetime.now(UTC)


def _limits(settings: Settings) -> SafetyLimits:
    return SafetyLimits(
        max_attachment_bytes=settings.max_attachment_bytes,
        max_decompressed_bytes=settings.max_decompressed_bytes,
        max_compression_ratio=settings.max_compression_ratio,
        max_zip_members=settings.max_zip_members,
    )


# --------------------------------------------------------------------------- steps


def _claim(db: Session, job_id: uuid.UUID) -> ProcessingJob | None:
    """Atomically move a queued parse job to running. None = nothing to do."""
    job = db.scalar(
        update(ProcessingJob)
        .where(
            ProcessingJob.id == job_id,
            ProcessingJob.status == JobStatus.QUEUED,
            ProcessingJob.task_type == JobTaskType.PARSE_ATTACHMENT,
        )
        .values(
            status=JobStatus.RUNNING,
            started_at=_now(),
            finished_at=None,
            attempts=ProcessingJob.attempts + 1,
        )
        .returning(ProcessingJob)
    )
    if job is not None:
        _ = job.attempts  # load before commit
    db.commit()
    return job


def _load_context(db: Session, job_id: uuid.UUID) -> _Context:
    """Re-validate every relationship inside the job's own organization."""
    row = db.execute(
        select(ProcessingJob, Attachment, Domain)
        .join(
            Attachment,
            (Attachment.organization_id == ProcessingJob.organization_id)
            & (Attachment.id == ProcessingJob.attachment_id),
        )
        .join(
            EmailIngestion,
            (EmailIngestion.organization_id == Attachment.organization_id)
            & (EmailIngestion.id == Attachment.ingestion_id),
        )
        .join(
            ReportingEndpoint,
            (ReportingEndpoint.organization_id == EmailIngestion.organization_id)
            & (ReportingEndpoint.id == EmailIngestion.reporting_endpoint_id),
        )
        .join(
            Domain,
            (Domain.organization_id == ReportingEndpoint.organization_id)
            & (Domain.id == ReportingEndpoint.domain_id),
        )
        .where(ProcessingJob.id == job_id)
    ).first()
    if row is None:
        raise ReportParseError(ParseErrorCode.CONTEXT_INVALID, "job has no valid tenant chain")
    job, attachment, domain = row
    # Parsed/failed attachments may be re-processed (replay is safe: report-level
    # dedup); rejected or quarantined content never reaches the parser.
    if attachment.status not in _PARSEABLE:
        raise ReportParseError(
            ParseErrorCode.CONTEXT_INVALID, f"attachment status is {attachment.status.value}"
        )
    if not attachment.storage_key:
        raise ReportParseError(ParseErrorCode.STORAGE_MISSING, "attachment has no stored file")
    return _Context(
        organization_id=job.organization_id,
        domain_id=domain.id,
        domain_name=domain.domain_name,
        attachment_id=attachment.id,
        storage_key=attachment.storage_key,
        sha256=attachment.sha256,
    )


def _read(storage: AttachmentStorage, ctx: _Context) -> bytes:
    try:
        data = storage.read(ctx.storage_key)
    except FileNotFoundError as exc:
        raise ReportParseError(ParseErrorCode.STORAGE_MISSING, "stored file not found") from exc
    if hashlib.sha256(data).hexdigest() != ctx.sha256:
        raise ReportParseError(ParseErrorCode.STORAGE_CORRUPT, "SHA-256 mismatch")
    return data


def _parse(
    data: bytes, parser: ReportParser, ctx: _Context, settings: Settings
) -> tuple[list[NormalizedReport], list[NormalizedTlsReport]]:
    try:
        _, documents = extract_report_documents(data, _limits(settings))
    except AttachmentRejected as exc:
        raise ReportParseError(ParseErrorCode.ATTACHMENT_REJECTED, exc.reason) from exc
    reports: list[NormalizedReport] = []
    tls_reports: list[NormalizedTlsReport] = []
    for document in documents:
        if is_tls_report(document):
            tls_reports.append(parse_tls_report(document, registered_domain=ctx.domain_name))
        else:
            report = parser.parse(document)
            validate_report(report, registered_domain=ctx.domain_name)
            reports.append(report)
    return reports, tls_reports


def _persist_tls(db: Session, ctx: _Context, report: NormalizedTlsReport) -> bool:
    """Insert one TLS report. Returns False if it was a duplicate."""
    report_id = db.scalar(
        pg_insert(TlsReport)
        .values(
            id=uuid.uuid4(),
            organization_id=ctx.organization_id,
            domain_id=ctx.domain_id,
            attachment_id=ctx.attachment_id,
            external_report_id=report.external_report_id,
            reporter_org=report.reporter_org,
            contact_info=report.contact_info,
            date_begin=report.date_begin,
            date_end=report.date_end,
            successful_sessions=report.successful_sessions,
            failed_sessions=report.failed_sessions,
            policies=report.policies,
        )
        .on_conflict_do_nothing(constraint="uq_tls_reports_identity")
        .returning(TlsReport.id)
    )
    return report_id is not None


def _any_pass(record: NormalizedRecord, method: AuthMethod) -> bool:
    return any(r.method == method and r.result == AuthResultValue.PASS for r in record.auth_results)


def _persist(db: Session, ctx: _Context, report: NormalizedReport) -> bool:
    """Insert one report with its records. Returns False if it was a duplicate."""
    report_id = db.scalar(
        pg_insert(DmarcReport)
        .values(
            id=uuid.uuid4(),
            organization_id=ctx.organization_id,
            domain_id=ctx.domain_id,
            attachment_id=ctx.attachment_id,
            external_report_id=report.external_report_id,
            reporter_org=report.reporter_org,
            reporter_email=report.reporter_email,
            date_begin=report.date_begin,
            date_end=report.date_end,
            policy_domain=report.policy_domain,
            policy_p=report.policy_p,
            policy_sp=report.policy_sp,
            policy_pct=report.policy_pct,
            policy_adkim=report.policy_adkim,
            policy_aspf=report.policy_aspf,
            policy_fo=report.policy_fo,
        )
        .on_conflict_do_nothing(constraint="uq_dmarc_reports_identity")
        .returning(DmarcReport.id)
    )
    if report_id is None:
        return False

    record_rows: list[dict[str, Any]] = []
    auth_rows: list[dict[str, Any]] = []
    for record in report.records:
        record_id = uuid.uuid4()
        record_rows.append(
            {
                "id": record_id,
                "organization_id": ctx.organization_id,
                "report_id": report_id,
                "source_ip": record.source_ip,
                "message_count": record.message_count,
                "header_from": record.header_from,
                "envelope_from": record.envelope_from,
                "envelope_to": record.envelope_to,
                "disposition": record.disposition,
                "eval_dkim": record.eval_dkim,
                "eval_spf": record.eval_spf,
                "override_reasons": list(record.override_reasons) or None,
                "derived_dmarc_pass": record.derived_dmarc_pass,
                "dkim_raw_pass": _any_pass(record, AuthMethod.DKIM),
                "spf_raw_pass": _any_pass(record, AuthMethod.SPF),
            }
        )
        for result in record.auth_results:
            auth_rows.append(
                {
                    "id": uuid.uuid4(),
                    "organization_id": ctx.organization_id,
                    "record_id": record_id,
                    "method": result.method,
                    "domain": result.domain,
                    "result": result.result,
                    "selector": result.selector,
                    "scope": result.scope,
                    "human_result": result.human_result,
                    "aligned": result.aligned,
                }
            )
    if record_rows:
        db.execute(insert(DmarcRecord), record_rows)
        # Queue new source IPs for naming (app/services/sender_names.py). Sorted so
        # concurrent jobs take the unique-index locks in the same order.
        ips = sorted({r["source_ip"] for r in record_rows}, key=str)
        db.execute(
            pg_insert(SenderName)
            .values([{"ip": ip} for ip in ips])
            .on_conflict_do_nothing(index_elements=["ip"])
        )
    if auth_rows:
        db.execute(insert(AuthResult), auth_rows)
    return True


def _finish_failed(
    sessions: Callable[[], Session], job_id: uuid.UUID, code: ParseErrorCode, detail: str
) -> None:
    with sessions() as db:
        job = db.get(ProcessingJob, job_id)
        if job is None:
            return
        job.status = JobStatus.FAILED
        job.error_code = code.value
        job.last_error = detail[:1000] or None
        job.finished_at = _now()
        if job.attachment_id is not None:
            db.execute(
                update(Attachment)
                .where(
                    Attachment.organization_id == job.organization_id,
                    Attachment.id == job.attachment_id,
                )
                .values(status=AttachmentStatus.FAILED, rejection_reason=code.value)
            )
        db.commit()


def _requeue(sessions: Callable[[], Session], job_id: uuid.UUID, detail: str) -> None:
    with sessions() as db:
        db.execute(
            update(ProcessingJob)
            .where(ProcessingJob.id == job_id, ProcessingJob.status == JobStatus.RUNNING)
            .values(status=JobStatus.QUEUED, last_error=detail[:1000], error_code="transient")
        )
        db.commit()


# --------------------------------------------------------------------------- entry point


def process_parse_job(
    sessions: Callable[[], Session],
    job_id: uuid.UUID,
    *,
    storage: AttachmentStorage,
    parser: ReportParser,
    settings: Settings | None = None,
    max_attempts: int = 5,
) -> ProcessResult:
    settings = settings or get_settings()

    with sessions() as db:
        job = _claim(db, job_id)
        attempt = job.attempts if job is not None else 0
    if job is None:
        return ProcessResult(JobOutcome.SKIPPED)

    try:
        with sessions() as db:
            ctx = _load_context(db, job_id)
            reports, tls_reports = _parse(_read(storage, ctx), parser, ctx, settings)
            created = sum(_persist(db, ctx, report) for report in reports)
            created += sum(_persist_tls(db, ctx, report) for report in tls_reports)
            db.execute(
                update(Attachment)
                .where(
                    Attachment.organization_id == ctx.organization_id,
                    Attachment.id == ctx.attachment_id,
                )
                .values(status=AttachmentStatus.PARSED, rejection_reason=None)
            )
            db.execute(
                update(ProcessingJob)
                .where(ProcessingJob.id == job_id)
                .values(
                    status=JobStatus.SUCCEEDED,
                    finished_at=_now(),
                    error_code=None,
                    last_error=None,
                )
            )
            db.commit()
    except ReportParseError as exc:
        logger.warning(
            "Report parsing failed", extra={"job_id": str(job_id), "error_code": exc.code.value}
        )
        _finish_failed(sessions, job_id, exc.code, exc.detail)
        return ProcessResult(JobOutcome.FAILED, error_code=exc.code.value)
    except TRANSIENT_ERRORS as exc:
        detail = type(exc).__name__  # driver messages may contain the DSN
        if attempt >= max_attempts:
            _finish_failed(sessions, job_id, ParseErrorCode.RETRIES_EXHAUSTED, detail)
            return ProcessResult(JobOutcome.FAILED, error_code=ParseErrorCode.RETRIES_EXHAUSTED)
        logger.warning("Report parsing will be retried", extra={"job_id": str(job_id)})
        _requeue(sessions, job_id, detail)
        return ProcessResult(JobOutcome.RETRY, error_code="transient")
    except Exception as exc:
        timed_out = type(exc).__name__ == "SoftTimeLimitExceeded"
        code = ParseErrorCode.TIMEOUT if timed_out else ParseErrorCode.INTERNAL_ERROR
        logger.exception("Report parsing crashed", extra={"job_id": str(job_id)})
        _finish_failed(sessions, job_id, code, type(exc).__name__)
        return ProcessResult(JobOutcome.FAILED, error_code=code.value)

    duplicates = len(reports) + len(tls_reports) - created
    logger.info(
        "Report parsed",
        extra={"job_id": str(job_id), "reports": created, "duplicates": duplicates},
    )
    return ProcessResult(JobOutcome.SUCCEEDED, reports_created=created, duplicates=duplicates)
