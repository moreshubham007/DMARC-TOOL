"""Phase 4 pure logic: attachment safety, MIME extraction, trusted recipient, IMAP parsing."""

import io
import uuid
import zipfile
from pathlib import Path

import pytest

from app.ingestion.imap_source import ImapError, ImapMailSource, parse_size_response
from app.ingestion.mime import extract_attachments, parse_message, sanitize_filename
from app.ingestion.recipient import trusted_recipient
from app.ingestion.safety import (
    AttachmentRejected,
    DetectedType,
    SafetyLimits,
    validate_attachment,
)
from app.ingestion.storage import LocalFileStorage
from tests.helpers import REPORT_XML, build_email, gzip_bytes, zip_bytes

TLS_JSON = b'{"organization-name": "r", "report-id": "1", "policies": []}'

LIMITS = SafetyLimits(
    max_attachment_bytes=1_000_000,
    max_decompressed_bytes=2_000_000,
    max_compression_ratio=200,
    max_zip_members=3,
)


def _rejected(data: bytes, limits: SafetyLimits = LIMITS) -> AttachmentRejected:
    with pytest.raises(AttachmentRejected) as exc:
        validate_attachment(data, limits)
    return exc.value


# --- accepted formats (by signature, not by name)


@pytest.mark.parametrize(
    ("data", "kind"),
    [
        (REPORT_XML, DetectedType.XML),
        (b"\xef\xbb\xbf" + REPORT_XML, DetectedType.XML),
        (gzip_bytes(REPORT_XML), DetectedType.GZIP),
        (zip_bytes({"report.xml": REPORT_XML}), DetectedType.ZIP),
        (TLS_JSON, DetectedType.JSON),
        (gzip_bytes(TLS_JSON), DetectedType.GZIP),
    ],
)
def test_valid_reports_accepted(data: bytes, kind: DetectedType) -> None:
    result = validate_attachment(data, LIMITS)
    assert result.detected_type == kind
    assert result.document_bytes >= len(TLS_JSON)


# --- rejected / quarantined


def test_unsupported_type_rejected() -> None:
    rejected = _rejected(b"MZ\x90\x00 fake executable")
    assert rejected.reason == "unsupported_file_type" and not rejected.quarantine


def test_oversized_attachment_rejected() -> None:
    assert _rejected(b"<" + b"a" * LIMITS.max_attachment_bytes).reason == "attachment_too_large"


def test_non_dmarc_xml_rejected() -> None:
    assert _rejected(b"<html><body>hi</body></html>").reason == "not_dmarc_aggregate_report"


def test_json_that_is_not_a_tls_report_rejected() -> None:
    assert _rejected(gzip_bytes(b'{"hello": "world"}')).reason == "not_tls_report"


@pytest.mark.parametrize(
    "xml",
    [
        b'<?xml version="1.0"?><!DOCTYPE feedback [<!ENTITY x SYSTEM "file:///etc/passwd">]><feedback>&x;</feedback>',
        b"<?xml version='1.0'?><!doctype feedback><feedback/>",
    ],
)
def test_xml_with_dtd_or_entities_quarantined(xml: bytes) -> None:
    rejected = _rejected(xml)
    assert rejected.reason == "xml_dtd_not_allowed" and rejected.quarantine
    assert _rejected(gzip_bytes(xml)).quarantine  # also inside archives
    assert _rejected(zip_bytes({"r.xml": xml})).quarantine


def test_gzip_bomb_quarantined() -> None:
    bomb = gzip_bytes(b"<feedback>" + b"A" * (LIMITS.max_decompressed_bytes + 10))
    rejected = _rejected(bomb)
    assert rejected.quarantine
    assert rejected.reason in {"decompressed_size_exceeded", "compression_ratio_exceeded"}


def test_zip_bomb_quarantined() -> None:
    bomb = zip_bytes({"r.xml": b"<feedback>" + b"A" * (LIMITS.max_decompressed_bytes + 10)})
    assert _rejected(bomb).reason == "decompressed_size_exceeded"


def test_high_compression_ratio_quarantined() -> None:
    limits = SafetyLimits(10_000_000, 50_000_000, max_compression_ratio=10, max_zip_members=3)
    data = gzip_bytes(b"<feedback>" + b"A" * 1_000_000 + b"</feedback>")
    assert _rejected(data, limits).reason == "compression_ratio_exceeded"


@pytest.mark.parametrize(
    "name", ["../../etc/cron.d/x.xml", "/abs/report.xml", "C:/win/report.xml", "..\\evil.xml"]
)
def test_zip_path_traversal_quarantined(name: str) -> None:
    rejected = _rejected(zip_bytes({name: REPORT_XML}))
    assert rejected.reason == "zip_path_traversal" and rejected.quarantine


def test_too_many_zip_members_quarantined() -> None:
    members = {f"r{i}.xml": REPORT_XML for i in range(LIMITS.max_zip_members + 1)}
    assert _rejected(zip_bytes(members)).reason == "too_many_zip_members"


def test_nested_archive_quarantined() -> None:
    inner = zip_bytes({"r.xml": REPORT_XML})
    assert _rejected(zip_bytes({"inner.zip": inner})).reason == "nested_archive"
    assert _rejected(gzip_bytes(gzip_bytes(REPORT_XML))).reason == "nested_archive"


def test_encrypted_zip_member_rejected() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("r.xml", REPORT_XML)
    data = bytearray(buffer.getvalue())
    data[6] |= 0x1  # local header general-purpose flag: encrypted
    central = data.rfind(b"PK\x01\x02")
    data[central + 8] |= 0x1  # central directory flag
    assert _rejected(bytes(data)).reason == "encrypted_zip_member"


@pytest.mark.parametrize(
    "data",
    [
        b"PK\x03\x04 truncated garbage",
        gzip_bytes(REPORT_XML)[:-12],
        b"\x1f\x8b\x08\x00garbage",
    ],
)
def test_corrupt_archives_rejected(data: bytes) -> None:
    assert not _rejected(data).quarantine


def test_empty_zip_rejected() -> None:
    # An empty archive has no local file header (starts PK\x05\x06), so signature
    # detection already refuses it before ZIP parsing.
    rejected = _rejected(zip_bytes({}))
    assert rejected.reason == "unsupported_file_type" and not rejected.quarantine


# --- MIME extraction


def test_extracts_report_attachments_only() -> None:
    raw = build_email(
        attachments=[
            ("report.zip", "application/zip", zip_bytes({"r.xml": REPORT_XML})),
            ("../../evil name.xml.gz", "application/gzip", gzip_bytes(REPORT_XML)),
        ]
    )
    result = extract_attachments(parse_message(raw), max_count=10)
    assert [a.filename for a in result.attachments] == ["report.zip", "evil_name.xml.gz"]
    assert result.skipped == 0  # the text body is not a candidate


def test_attachment_count_limit() -> None:
    raw = build_email(attachments=[(f"r{i}.xml", "text/xml", REPORT_XML) for i in range(5)])
    result = extract_attachments(parse_message(raw), max_count=2)
    assert len(result.attachments) == 2 and result.skipped == 3


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("report.xml", "report.xml"),
        ("..\\..\\x.zip", "x.zip"),
        ("a/b/c d;rm.gz", "c_d_rm.gz"),
        ("..", None),
        (None, None),
    ],
)
def test_sanitize_filename(raw: str | None, expected: str | None) -> None:
    assert sanitize_filename(raw) == expected


# --- trusted recipient


def test_trusted_recipient_uses_topmost_delivery_header_not_to() -> None:
    raw = build_email(
        delivered_to=["reports+real@reports.test.example", "reports+forged@reports.test.example"],
        to="reports+to-header@reports.test.example",
    )
    assert (
        trusted_recipient(parse_message(raw), "Delivered-To") == "reports+real@reports.test.example"
    )


def test_no_delivery_header_means_no_recipient() -> None:
    raw = build_email(to="reports+to-header@reports.test.example")
    assert trusted_recipient(parse_message(raw), "Delivered-To") is None


# --- IMAP helpers


def test_parse_size_response_handles_field_order() -> None:
    lines: list[bytes | tuple[bytes, bytes] | None] = [
        b"1 (UID 101 RFC822.SIZE 2048)",
        b"2 (RFC822.SIZE 4096 UID 102)",
        None,
    ]
    assert parse_size_response(lines) == {101: 2048, 102: 4096}


def test_imap_source_requires_configuration() -> None:
    with pytest.raises(ImapError):
        ImapMailSource(host="", port=993, username="u", password="p")


# --- storage


def test_storage_is_content_addressed_and_rejects_foreign_keys(tmp_path: Path) -> None:
    storage = LocalFileStorage(tmp_path)
    org = uuid.uuid4()
    sha = "ab" + "0" * 62
    key = storage.save(org, sha, b"data")
    assert key == f"attachments/{org}/ab/{sha}"
    assert storage.save(org, sha, b"data") == key  # idempotent
    assert storage.read(key) == b"data"
    with pytest.raises(ValueError):
        storage.read("../../etc/passwd")
