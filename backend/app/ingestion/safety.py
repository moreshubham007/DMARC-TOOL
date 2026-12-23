"""Validate untrusted report attachments before they are stored or parsed (plan §7.3).

- File type comes from the content signature, never the filename or MIME type.
- Archives are decompressed in memory with hard output caps (ZIP/GZIP bombs) and a
  compression-ratio limit; nothing is ever extracted to disk (no path traversal),
  but suspicious member names are still quarantined.
- Nested archives, encrypted members and XML with DTD/ENTITY declarations (XXE) are
  quarantined. Full XML parsing with external entities disabled happens in Phase 5.
- Two report formats are accepted: DMARC aggregate reports (XML) and SMTP TLS reports
  (TLS-RPT, RFC 8460: JSON, usually gzipped).
"""

import io
import zipfile
import zlib
from dataclasses import dataclass
from enum import StrEnum

ZIP_MAGIC = b"PK\x03\x04"
GZIP_MAGIC = b"\x1f\x8b"
UTF8_BOM = b"\xef\xbb\xbf"
_CHUNK = 64 * 1024


class DetectedType(StrEnum):
    XML = "xml"
    JSON = "json"  # SMTP TLS report
    ZIP = "zip"
    GZIP = "gzip"


@dataclass(frozen=True)
class SafetyLimits:
    max_attachment_bytes: int
    max_decompressed_bytes: int
    max_compression_ratio: int
    max_zip_members: int


@dataclass(frozen=True)
class ValidatedAttachment:
    detected_type: DetectedType
    document_bytes: int  # total decompressed report size


class AttachmentRejected(Exception):
    """`quarantine=True` marks content that looks malicious rather than merely unsupported."""

    def __init__(self, reason: str, *, quarantine: bool = False) -> None:
        super().__init__(reason)
        self.reason = reason
        self.quarantine = quarantine


def detect_type(data: bytes) -> DetectedType | None:
    if data.startswith(ZIP_MAGIC):
        return DetectedType.ZIP
    if data.startswith(GZIP_MAGIC):
        return DetectedType.GZIP
    body = data.removeprefix(UTF8_BOM).lstrip()
    if body.startswith(b"<"):
        return DetectedType.XML
    if body.startswith(b"{"):
        return DetectedType.JSON
    return None


def validate_attachment(data: bytes, limits: SafetyLimits) -> ValidatedAttachment:
    kind, documents = extract_report_documents(data, limits)
    return ValidatedAttachment(kind, sum(len(d) for d in documents))


def is_tls_report(document: bytes) -> bool:
    """True for a TLS-RPT JSON document, False for DMARC XML (as extract_report_documents
    returns them)."""
    return detect_type(document) == DetectedType.JSON


def extract_report_documents(data: bytes, limits: SafetyLimits) -> tuple[DetectedType, list[bytes]]:
    """Decompress (in memory, capped) and safety-check; return the report document(s),
    each DMARC XML or TLS-RPT JSON.

    Used at ingestion (Phase 4) and again by the parser (Phase 5), so stored
    attachments are re-checked under the current limits before parsing.
    """
    if len(data) > limits.max_attachment_bytes:
        raise AttachmentRejected("attachment_too_large")
    kind = detect_type(data)
    if kind is None:
        raise AttachmentRejected("unsupported_file_type")

    if kind in (DetectedType.XML, DetectedType.JSON):
        if len(data) > limits.max_decompressed_bytes:
            raise AttachmentRejected(f"{kind.value}_too_large")
        _check_document(data)
        return kind, [data]

    if kind == DetectedType.GZIP:
        document = _gunzip_capped(data, limits)
        _check_ratio(len(document), len(data), limits)
        _check_document(document)
        return kind, [document]

    return kind, _unzip_checked(data, limits)


def _check_ratio(uncompressed: int, compressed: int, limits: SafetyLimits) -> None:
    if uncompressed > limits.max_compression_ratio * max(compressed, 1):
        raise AttachmentRejected("compression_ratio_exceeded", quarantine=True)


def _check_document(content: bytes) -> None:
    kind = detect_type(content)
    if kind in (DetectedType.ZIP, DetectedType.GZIP):
        raise AttachmentRejected("nested_archive", quarantine=True)
    if kind == DetectedType.JSON:
        # Field names every TLS-RPT report has (RFC 8460 section 4.4); parsedmarc checks the rest.
        if b'"policies"' not in content or b'"report-id"' not in content:
            raise AttachmentRejected("not_tls_report")
        return
    body = content.removeprefix(UTF8_BOM).lstrip()
    if not body.startswith(b"<"):
        raise AttachmentRejected("not_xml")
    lowered = body.lower()
    if b"<!doctype" in lowered or b"<!entity" in lowered:
        raise AttachmentRejected("xml_dtd_not_allowed", quarantine=True)
    if b"feedback" not in lowered[:65536]:
        raise AttachmentRejected("not_dmarc_aggregate_report")


def _gunzip_capped(data: bytes, limits: SafetyLimits) -> bytes:
    cap = limits.max_decompressed_bytes
    decompressor = zlib.decompressobj(wbits=16 + zlib.MAX_WBITS)
    out = bytearray()
    pending = data
    try:
        while pending and not decompressor.eof:
            out += decompressor.decompress(pending, cap + 1 - len(out))
            if len(out) > cap:
                raise AttachmentRejected("decompressed_size_exceeded", quarantine=True)
            pending = decompressor.unconsumed_tail
    except zlib.error as exc:
        raise AttachmentRejected("corrupt_gzip") from exc
    if not decompressor.eof:
        raise AttachmentRejected("truncated_gzip")
    if decompressor.unused_data.strip(b"\x00"):
        raise AttachmentRejected("multiple_gzip_members", quarantine=True)
    return bytes(out)


def _unsafe_member_name(name: str) -> bool:
    normalized = name.replace("\\", "/")
    return (
        normalized.startswith("/")
        or (len(normalized) > 1 and normalized[1] == ":")
        or ".." in normalized.split("/")
        or "\x00" in normalized
    )


def _unzip_checked(data: bytes, limits: SafetyLimits) -> list[bytes]:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError) as exc:
        raise AttachmentRejected("corrupt_zip") from exc

    with archive:
        members = [m for m in archive.infolist() if not m.is_dir()]
        if not members:
            raise AttachmentRejected("empty_zip")
        if len(members) > limits.max_zip_members:
            raise AttachmentRejected("too_many_zip_members", quarantine=True)

        total = 0
        documents: list[bytes] = []
        for member in members:
            if _unsafe_member_name(member.filename):
                raise AttachmentRejected("zip_path_traversal", quarantine=True)
            if member.flag_bits & 0x1:
                raise AttachmentRejected("encrypted_zip_member")
            content = bytearray()
            try:
                with archive.open(member) as stream:  # actual bytes, not the declared size
                    while chunk := stream.read(_CHUNK):
                        content += chunk
                        if total + len(content) > limits.max_decompressed_bytes:
                            raise AttachmentRejected("decompressed_size_exceeded", quarantine=True)
            except (zipfile.BadZipFile, zlib.error, NotImplementedError, EOFError) as exc:
                raise AttachmentRejected("corrupt_zip") from exc
            _check_document(bytes(content))
            total += len(content)
            documents.append(bytes(content))

        _check_ratio(total, len(data), limits)
        return documents
