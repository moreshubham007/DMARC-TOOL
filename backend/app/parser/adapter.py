"""Parser interface. The rest of the application depends on this, not on parsedmarc."""

from enum import StrEnum
from typing import Protocol

from app.parser.schemas import NormalizedReport


class ParseErrorCode(StrEnum):
    """Classification stored on failed jobs (plan Phase 5: parser error classification)."""

    UNSAFE_XML = "unsafe_xml"  # DTD / entity declarations
    INVALID_XML = "invalid_xml"  # not well-formed
    INVALID_REPORT = "invalid_report"  # well-formed but not a valid aggregate report
    VALIDATION_FAILED = "validation_failed"  # parsed, but fails our data rules
    DOMAIN_MISMATCH = "domain_mismatch"  # report is for a domain the endpoint does not own
    ATTACHMENT_REJECTED = "attachment_rejected"  # failed re-validation of the stored file
    STORAGE_MISSING = "storage_missing"
    STORAGE_CORRUPT = "storage_corrupt"  # SHA-256 no longer matches
    CONTEXT_INVALID = "context_invalid"  # job/attachment/tenant relationship broken
    TIMEOUT = "parse_timeout"
    RETRIES_EXHAUSTED = "retries_exhausted"
    INTERNAL_ERROR = "internal_error"


class ReportParseError(Exception):
    """Permanent failure: retrying the same input will not help."""

    def __init__(self, code: ParseErrorCode, detail: str = "") -> None:
        super().__init__(f"{code.value}: {detail}" if detail else code.value)
        self.code = code
        self.detail = detail[:500]


class ReportParser(Protocol):
    def parse(self, xml: bytes) -> NormalizedReport:
        """Parse ONE aggregate report XML document. Raises ReportParseError."""
        ...
