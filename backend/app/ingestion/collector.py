"""Central mailbox collector (plan §7.2).

Per message:
 1. Claim (mailbox, folder, UIDVALIDITY, UID) in PostgreSQL - idempotent, and row-locked
    so two collectors never process the same message concurrently.
 2. Size check, fetch, parse headers.
 3. Resolve the TRUSTED recipient (provider delivery header, not To:) -> token hash ->
    active reporting endpoint -> organization. Unknown recipients are recorded as
    `unmatched` and their attachments are never extracted.
 4. Extract, validate (safety.py) and store attachments; create parse jobs.
 5. COMMIT. Only then: dispatch jobs to the queue and mark the IMAP message processed.

A crash anywhere before step 5 leaves the message unprocessed on the server; the next
poll re-claims the same row and retries (up to MAX_INGESTION_ATTEMPTS). A crash after
the commit but before marking leaves a committed final state; the next poll sees it and
only marks the message. Nothing is lost and nothing is ingested twice.

Run: python -m app.ingestion.collector   (from backend/)
"""

import hashlib
import imaplib
import logging
import signal
import threading
import uuid
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import parseaddr, parsedate_to_datetime
from enum import StrEnum
from types import FrameType

from sqlalchemy import exists, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.database.models import (
    Attachment,
    Domain,
    EmailIngestion,
    MailboxAccount,
    ProcessingJob,
    ReportingEndpoint,
)
from app.database.models.enums import (
    AttachmentStatus,
    DomainStatus,
    EndpointStatus,
    IngestionStatus,
    JobTaskType,
    MailboxStatus,
)
from app.database.session import get_sessionmaker
from app.ingestion.imap_source import ImapError, ImapMailSource
from app.ingestion.mailbox import CredentialError, ensure_central_mailbox, resolve_credential
from app.ingestion.mime import extract_attachments, parse_message
from app.ingestion.recipient import trusted_recipient
from app.ingestion.safety import AttachmentRejected, SafetyLimits, validate_attachment
from app.ingestion.source import MailSource, MessageRef
from app.ingestion.storage import AttachmentStorage, LocalFileStorage
from app.services import reporting_tokens
from app.workers.jobs import CeleryDispatcher, JobDispatcher, dispatch_jobs

logger = logging.getLogger(__name__)

FINAL_STATUSES = frozenset(
    {
        IngestionStatus.EXTRACTED,
        IngestionStatus.DUPLICATE,
        IngestionStatus.UNMATCHED,
        IngestionStatus.QUARANTINED,
        IngestionStatus.REJECTED,
        IngestionStatus.FAILED,
    }
)
# Failures of the mailbox or database connection abort the poll without counting
# against the message's attempts.
INFRASTRUCTURE_ERRORS: tuple[type[BaseException], ...] = (
    OSError,
    imaplib.IMAP4.error,
    ImapError,
    OperationalError,
)
MAX_BACKOFF_SECONDS = 900


class Outcome(StrEnum):
    EXTRACTED = "extracted"
    DUPLICATE = "duplicate"
    UNMATCHED = "unmatched"
    QUARANTINED = "quarantined"
    REJECTED = "rejected"
    ALREADY_DONE = "already_done"
    IN_PROGRESS = "in_progress"
    RETRY = "retry"
    FAILED = "failed"


_STATUS_OUTCOME = {
    IngestionStatus.EXTRACTED: Outcome.EXTRACTED,
    IngestionStatus.DUPLICATE: Outcome.DUPLICATE,
    IngestionStatus.UNMATCHED: Outcome.UNMATCHED,
    IngestionStatus.QUARANTINED: Outcome.QUARANTINED,
    IngestionStatus.REJECTED: Outcome.REJECTED,
    IngestionStatus.FAILED: Outcome.FAILED,
}


def _clip(value: str | None, length: int) -> str | None:
    value = (value or "").strip()
    return value[:length] or None


def _header_date(message: EmailMessage) -> datetime | None:
    raw = message.get("Date")
    if not raw:
        return None
    try:
        parsed = parsedate_to_datetime(str(raw))
    except (TypeError, ValueError, IndexError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


class Collector:
    def __init__(
        self,
        *,
        session_factory: Callable[[], Session],
        source: MailSource,
        storage: AttachmentStorage,
        dispatcher: JobDispatcher,
        settings: Settings,
    ) -> None:
        self._sessions = session_factory
        self._source = source
        self._storage = storage
        self._dispatcher = dispatcher
        self._settings = settings
        self._limits = SafetyLimits(
            max_attachment_bytes=settings.max_attachment_bytes,
            max_decompressed_bytes=settings.max_decompressed_bytes,
            max_compression_ratio=settings.max_compression_ratio,
            max_zip_members=settings.max_zip_members,
        )

    # ------------------------------------------------------------------ polling

    def poll_once(self) -> Counter[Outcome]:
        mailbox_id = self._mailbox_id()
        counts: Counter[Outcome] = Counter()
        uidvalidity = self._source.open()
        try:
            for ref in self._source.list_pending(self._settings.imap_max_messages_per_poll):
                counts[self._handle(mailbox_id, uidvalidity, ref)] += 1
        finally:
            self._source.close()
        self._record_poll(mailbox_id, success=True)
        return counts

    def run_forever(self, stop: threading.Event) -> None:
        interval = self._settings.mailbox_poll_interval_seconds
        delay = interval
        while not stop.is_set():
            try:
                counts = self.poll_once()
                logger.info("Mailbox poll complete", extra={"outcomes": dict(counts)})
                delay = interval
            except Exception as exc:
                # Type only: messages from IMAP/DB drivers may contain hostnames or DSNs.
                logger.error("Mailbox poll failed: %s", type(exc).__name__)
                self._safe_record_failure()
                delay = min(max(delay, interval) * 2, MAX_BACKOFF_SECONDS)
            stop.wait(delay)

    # ------------------------------------------------------------------ per message

    def _handle(self, mailbox_id: uuid.UUID, uidvalidity: int, ref: MessageRef) -> Outcome:
        try:
            outcome, job_ids, mark = self._process(mailbox_id, uidvalidity, ref)
        except INFRASTRUCTURE_ERRORS:
            raise  # abort this poll; message stays unprocessed, no attempt consumed
        except Exception:
            logger.exception("Message processing failed", extra={"imap_uid": ref.uid})
            outcome, mark = self._record_failure(mailbox_id, uidvalidity, ref.uid)
            job_ids = []

        if job_ids:
            dispatch_jobs(self._sessions, self._dispatcher, job_ids)
        if mark:
            try:
                self._source.mark_processed(ref.uid)
            except INFRASTRUCTURE_ERRORS:
                # State is committed; the next poll will see a final status and mark it.
                logger.warning("Could not mark message processed", extra={"imap_uid": ref.uid})
        return outcome

    def _claim(
        self, db: Session, mailbox_id: uuid.UUID, uidvalidity: int, uid: int
    ) -> EmailIngestion | None:
        db.execute(
            pg_insert(EmailIngestion)
            .values(
                id=uuid.uuid4(),
                mailbox_account_id=mailbox_id,
                imap_folder=self._source.folder,
                imap_uidvalidity=uidvalidity,
                imap_uid=uid,
                status=IngestionStatus.RECEIVED,
                attempts=0,
            )
            .on_conflict_do_nothing(
                index_elements=["mailbox_account_id", "imap_folder", "imap_uidvalidity", "imap_uid"]
            )
        )
        return db.scalar(
            select(EmailIngestion)
            .where(
                EmailIngestion.mailbox_account_id == mailbox_id,
                EmailIngestion.imap_folder == self._source.folder,
                EmailIngestion.imap_uidvalidity == uidvalidity,
                EmailIngestion.imap_uid == uid,
            )
            .with_for_update(skip_locked=True)
        )

    def _process(
        self, mailbox_id: uuid.UUID, uidvalidity: int, ref: MessageRef
    ) -> tuple[Outcome, list[uuid.UUID], bool]:
        settings = self._settings
        with self._sessions() as db:
            ingestion = self._claim(db, mailbox_id, uidvalidity, ref.uid)
            if ingestion is None:
                db.rollback()
                return Outcome.IN_PROGRESS, [], False
            if ingestion.status in FINAL_STATUSES:
                db.commit()
                return Outcome.ALREADY_DONE, [], True

            ingestion.attempts += 1
            if ref.size > settings.max_email_bytes:
                return self._finish(db, ingestion, IngestionStatus.REJECTED, "email_too_large")

            raw = self._source.fetch(ref.uid)
            ingestion.size_bytes = len(raw)
            if len(raw) > settings.max_email_bytes:
                return self._finish(db, ingestion, IngestionStatus.REJECTED, "email_too_large")

            message = parse_message(raw)
            ingestion.message_id = _clip(str(message.get("Message-ID", "")), 998)
            ingestion.sender = _clip(parseaddr(str(message.get("From", "")))[1], 320)
            ingestion.received_at = _header_date(message)

            recipient = trusted_recipient(message, settings.imap_recipient_header)
            endpoint = self._resolve_endpoint(db, recipient) if recipient else None
            if endpoint is None:
                code = "no_trusted_recipient" if recipient is None else "unknown_recipient"
                return self._finish(db, ingestion, IngestionStatus.UNMATCHED, code)

            ingestion.organization_id = endpoint.organization_id
            ingestion.reporting_endpoint_id = endpoint.id
            # Write the tenant now: attachments reference (organization_id, ingestion_id)
            # through a composite FK, and there is no ORM relationship to order the flush.
            db.flush()
            if self._is_duplicate_delivery(db, ingestion):
                return self._finish(db, ingestion, IngestionStatus.DUPLICATE, "duplicate_message")

            job_ids, status, error_code = self._store_attachments(db, ingestion, message)
            ingestion.status = status
            ingestion.error_code = error_code
            db.commit()
            logger.info(
                "Email ingested",
                extra={
                    "ingestion_id": str(ingestion.id),
                    "endpoint_id": str(endpoint.id),
                    "status": status.value,
                    "jobs": len(job_ids),
                },
            )
            return _STATUS_OUTCOME[status], job_ids, True

    def _store_attachments(
        self, db: Session, ingestion: EmailIngestion, message: EmailMessage
    ) -> tuple[list[uuid.UUID], IngestionStatus, str | None]:
        assert ingestion.organization_id is not None  # noqa: S101 - set by caller
        extraction = extract_attachments(message, self._settings.max_attachments_per_email)
        job_ids: list[uuid.UUID] = []
        seen: set[str] = set()
        quarantined = 0
        for item in extraction.attachments:
            sha256 = hashlib.sha256(item.payload).hexdigest()
            if sha256 in seen:
                continue
            seen.add(sha256)
            attachment = Attachment(
                organization_id=ingestion.organization_id,
                ingestion_id=ingestion.id,
                filename=item.filename,
                sha256=sha256,
                size_bytes=len(item.payload),
                declared_content_type=_clip(item.content_type, 127),
            )
            try:
                validated = validate_attachment(item.payload, self._limits)
                attachment.detected_type = validated.detected_type.value
                attachment.storage_key = self._storage.save(
                    ingestion.organization_id, sha256, item.payload
                )
                attachment.status = AttachmentStatus.ACCEPTED
            except AttachmentRejected as rejected:
                attachment.status = (
                    AttachmentStatus.QUARANTINED
                    if rejected.quarantine
                    else AttachmentStatus.REJECTED
                )
                attachment.rejection_reason = rejected.reason
                quarantined += rejected.quarantine
            db.add(attachment)
            db.flush()
            if attachment.status == AttachmentStatus.ACCEPTED:
                job = ProcessingJob(
                    organization_id=ingestion.organization_id,
                    ingestion_id=ingestion.id,
                    attachment_id=attachment.id,
                    task_type=JobTaskType.PARSE_ATTACHMENT,
                )
                db.add(job)
                db.flush()
                job_ids.append(job.id)

        too_many = "too_many_attachments" if extraction.skipped else None
        if job_ids:
            return job_ids, IngestionStatus.EXTRACTED, too_many
        if quarantined:
            return [], IngestionStatus.QUARANTINED, "suspicious_attachment"
        if not extraction.attachments:
            return [], IngestionStatus.REJECTED, too_many or "no_report_attachment"
        return [], IngestionStatus.REJECTED, too_many or "no_valid_attachment"

    def _finish(
        self, db: Session, ingestion: EmailIngestion, status: IngestionStatus, code: str
    ) -> tuple[Outcome, list[uuid.UUID], bool]:
        ingestion.status = status
        ingestion.error_code = code
        db.commit()
        logger.info(
            "Email not ingested",
            extra={"ingestion_id": str(ingestion.id), "status": status.value, "reason": code},
        )
        return _STATUS_OUTCOME[status], [], True

    def _record_failure(
        self, mailbox_id: uuid.UUID, uidvalidity: int, uid: int
    ) -> tuple[Outcome, bool]:
        with self._sessions() as db:
            ingestion = self._claim(db, mailbox_id, uidvalidity, uid)
            if ingestion is None:
                db.rollback()
                return Outcome.IN_PROGRESS, False
            if ingestion.status in FINAL_STATUSES:
                db.commit()
                return Outcome.ALREADY_DONE, True
            ingestion.attempts += 1
            ingestion.error_code = "processing_error"
            if ingestion.attempts >= self._settings.max_ingestion_attempts:
                ingestion.status = IngestionStatus.FAILED
                db.commit()
                return Outcome.FAILED, True
            db.commit()
            return Outcome.RETRY, False

    # ------------------------------------------------------------------ lookups

    def _resolve_endpoint(self, db: Session, address: str) -> ReportingEndpoint | None:
        token = reporting_tokens.extract_token(
            address, self._settings.reporting_local_part, self._settings.reporting_domain
        )
        if token is None:
            return None
        return db.scalar(
            select(ReportingEndpoint)
            .join(
                Domain,
                (Domain.organization_id == ReportingEndpoint.organization_id)
                & (Domain.id == ReportingEndpoint.domain_id),
            )
            .where(
                ReportingEndpoint.recipient_token_hash == reporting_tokens.hash_token(token),
                ReportingEndpoint.status == EndpointStatus.ACTIVE,
                Domain.status != DomainStatus.DISABLED,
            )
        )

    def _is_duplicate_delivery(self, db: Session, ingestion: EmailIngestion) -> bool:
        if not ingestion.message_id:
            return False  # report-level deduplication (Phase 5) still applies
        return bool(
            db.scalar(
                select(
                    exists().where(
                        EmailIngestion.organization_id == ingestion.organization_id,
                        EmailIngestion.reporting_endpoint_id == ingestion.reporting_endpoint_id,
                        EmailIngestion.message_id == ingestion.message_id,
                        EmailIngestion.status == IngestionStatus.EXTRACTED,
                        EmailIngestion.id != ingestion.id,
                    )
                )
            )
        )

    # ------------------------------------------------------------------ mailbox state

    def _mailbox_id(self) -> uuid.UUID:
        with self._sessions() as db:
            mailbox = ensure_central_mailbox(db, self._settings)
            db.commit()
            return mailbox.id

    def _record_poll(self, mailbox_id: uuid.UUID, *, success: bool) -> None:
        now = datetime.now(UTC)
        values: dict[str, object] = {"last_polled_at": now}
        if success:
            values |= {"last_successful_poll_at": now, "status": MailboxStatus.ACTIVE}
        else:
            values["status"] = MailboxStatus.ERROR
        with self._sessions() as db:
            db.execute(
                update(MailboxAccount).where(MailboxAccount.id == mailbox_id).values(**values)
            )
            db.commit()

    def _safe_record_failure(self) -> None:
        try:
            self._record_poll(self._mailbox_id(), success=False)
        except Exception:
            logger.warning("Could not record mailbox poll failure")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = get_settings()
    try:
        password = resolve_credential("setting:IMAP_PASSWORD", settings)
    except CredentialError:
        logger.error("IMAP is not configured: set IMAP_HOST, IMAP_USERNAME and IMAP_PASSWORD")
        return 2
    source = ImapMailSource(
        host=settings.imap_host,
        port=settings.imap_port,
        username=settings.imap_username,
        password=password,
        folder=settings.imap_folder,
    )
    collector = Collector(
        session_factory=get_sessionmaker(),
        source=source,
        storage=LocalFileStorage(settings.storage_dir),
        dispatcher=CeleryDispatcher(),
        settings=settings,
    )
    stop = threading.Event()

    def _stop(signum: int, frame: FrameType | None) -> None:
        logger.info("Stopping collector")
        stop.set()

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    logger.info("Collector started", extra={"folder": settings.imap_folder})
    collector.run_forever(stop)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
