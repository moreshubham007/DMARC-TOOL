"""Phase 5 parser: fixtures from several reporters, normalization, validation,
alignment, XML safety and the no-network guarantee. No database."""

import socket
from datetime import UTC, datetime, timedelta
from ipaddress import IPv6Address
from pathlib import Path

import pytest

from app.database.models.enums import (
    AlignmentMode,
    AuthMethod,
    AuthResultValue,
    Disposition,
    DmarcPolicy,
    PolicyEvalResult,
    SpfScope,
)
from app.ingestion.safety import SafetyLimits, extract_report_documents
from app.parser.adapter import ParseErrorCode, ReportParseError
from app.parser.normalizer import is_aligned
from app.parser.parsedmarc_adapter import ParsedmarcParser
from app.parser.schemas import NormalizedReport
from app.parser.validator import validate_report
from tests.helpers import gzip_bytes, zip_bytes

FIXTURES = Path(__file__).parent / "fixtures" / "reports"
BEGIN = datetime(2026, 1, 1, tzinfo=UTC)
LIMITS = SafetyLimits(5_000_000, 50_000_000, 200, 5)


def fixture(name: str) -> bytes:
    return (FIXTURES / f"{name}.xml").read_bytes()


def parse(xml: bytes) -> NormalizedReport:
    return ParsedmarcParser().parse(xml)


def _error(xml: bytes) -> ParseErrorCode:
    with pytest.raises(ReportParseError) as exc:
        parse(xml)
    return exc.value.code


# --- reporter fixtures


def test_google_report() -> None:
    report = parse(fixture("google"))
    assert (report.reporter_org, report.external_report_id) == ("google.com", "9001000000000000001")
    assert report.date_begin == BEGIN  # epoch seconds -> UTC, never local time
    assert report.date_end == BEGIN + timedelta(seconds=86399)
    assert (report.policy_domain, report.policy_p, report.policy_pct) == (
        "acme.example",
        DmarcPolicy.NONE,
        100,
    )
    good, bad = report.records
    assert good.derived_dmarc_pass and good.message_count == 12
    dkim = next(a for a in good.auth_results if a.method == AuthMethod.DKIM)
    assert (dkim.selector, dkim.aligned) == ("google", True)
    assert not bad.derived_dmarc_pass
    assert bad.auth_results[0].result == AuthResultValue.SOFTFAIL


def test_microsoft_raw_spf_pass_without_alignment_is_dmarc_fail() -> None:
    report = parse(fixture("microsoft"))
    (record,) = report.records
    (spf,) = record.auth_results
    assert spf.result == AuthResultValue.PASS and spf.scope == SpfScope.MFROM
    assert spf.aligned is False  # bulk-mailer.example vs acme.example
    assert record.eval_spf == PolicyEvalResult.FAIL
    assert record.derived_dmarc_pass is False
    assert record.disposition == Disposition.QUARANTINE
    assert (record.envelope_from, record.envelope_to) == ("bulk-mailer.example", "outlook.example")


def test_yahoo_multiple_dkim_results_ipv6_and_override() -> None:
    (record,) = parse(fixture("yahoo")).records
    assert record.source_ip == IPv6Address("2001:db8::25")
    dkims = [a for a in record.auth_results if a.method == AuthMethod.DKIM]
    assert [(d.domain, d.aligned) for d in dkims] == [
        ("acme.example", True),  # relaxed: same organizational domain as news.acme.example
        ("esp-signing.example", False),
    ]
    assert record.derived_dmarc_pass is True
    assert record.override_reasons == ({"type": "forwarded", "comment": "mailing list"},)


def test_rfc9990_report_with_strict_alignment() -> None:
    report = parse(fixture("rfc9990"))
    assert report.schema == "rfc9990"
    assert report.policy_adkim == AlignmentMode.STRICT
    (record,) = report.records
    dkim = next(a for a in record.auth_results if a.method == AuthMethod.DKIM)
    assert (
        dkim.result == AuthResultValue.PASS and dkim.aligned is False
    )  # strict: subdomain != domain
    assert record.derived_dmarc_pass is False


@pytest.mark.parametrize("name", ["google", "microsoft", "yahoo", "rfc9990"])
@pytest.mark.parametrize("wrap", ["xml", "gzip", "zip"])
def test_fixtures_parse_from_every_container(name: str, wrap: str) -> None:
    raw = fixture(name)
    data = {"xml": raw, "gzip": gzip_bytes(raw), "zip": zip_bytes({f"{name}.xml": raw})}[wrap]
    _, documents = extract_report_documents(data, LIMITS)
    assert parse(documents[0]).policy_domain == "acme.example"


def test_zip_with_several_reports_yields_each() -> None:
    data = zip_bytes({"a.xml": fixture("google"), "b.xml": fixture("yahoo")})
    _, documents = extract_report_documents(data, LIMITS)
    assert [parse(d).reporter_org for d in documents] == ["google.com", "Yahoo"]


def test_parsing_never_uses_the_network(monkeypatch: pytest.MonkeyPatch) -> None:
    attempts: list[object] = []

    def deny(*args: object, **kwargs: object) -> None:
        attempts.append(args)
        raise OSError("network disabled in test")

    monkeypatch.setattr(socket.socket, "connect", deny)
    monkeypatch.setattr(socket, "getaddrinfo", deny)
    monkeypatch.setattr(socket, "gethostbyaddr", deny)
    for name in ["google", "microsoft", "yahoo", "rfc9990"]:
        parse(fixture(name))
    assert attempts == []


# --- error classification


def test_xml_with_dtd_is_refused_before_parsedmarc() -> None:
    xxe = b'<?xml version="1.0"?><!DOCTYPE f [<!ENTITY x SYSTEM "file:///etc/passwd">]><feedback>&x;</feedback>'
    assert _error(xxe) == ParseErrorCode.UNSAFE_XML


@pytest.mark.parametrize(
    ("xml", "code"),
    [
        (b"<feedback><report_metadata>", ParseErrorCode.INVALID_XML),
        (b"<feedback><report_metadata/></feedback>", ParseErrorCode.INVALID_REPORT),
        (
            fixture("google").replace(
                b"<source_ip>192.0.2.10</source_ip>", b"<source_ip>999.1.1.1</source_ip>"
            ),
            ParseErrorCode.VALIDATION_FAILED,
        ),
        (
            fixture("google").replace(
                b"<disposition>none</disposition>", b"<disposition>discard</disposition>", 1
            ),
            ParseErrorCode.VALIDATION_FAILED,
        ),
        (
            fixture("google").replace(b"<begin>1767225600</begin>", b"<begin>soon</begin>"),
            ParseErrorCode.INVALID_REPORT,
        ),
    ],
)
def test_invalid_reports_are_classified(xml: bytes, code: ParseErrorCode) -> None:
    assert _error(xml) == code


# --- validation rules


def test_report_must_belong_to_the_registered_domain() -> None:
    report = parse(fixture("google"))
    validate_report(report, registered_domain="acme.example")
    with pytest.raises(ReportParseError) as exc:
        validate_report(report, registered_domain="other.example")
    assert exc.value.code == ParseErrorCode.DOMAIN_MISMATCH
    # A parent domain's report must not land on a subdomain registration either.
    with pytest.raises(ReportParseError):
        validate_report(report, registered_domain="mail.acme.example")


def test_subdomain_reports_are_accepted() -> None:
    xml = fixture("google").replace(
        b"<domain>acme.example</domain>", b"<domain>eu.acme.example</domain>", 1
    )
    validate_report(parse(xml), registered_domain="acme.example")


@pytest.mark.parametrize(
    ("begin", "end"),
    [
        (1767311999, 1767225600),  # ends before it begins
        (1767225600, 1767225600 + 40 * 86400),  # longer than 31 days
        (946684800, 946771199),  # year 2000
    ],
)
def test_implausible_periods_rejected(begin: int, end: int) -> None:
    xml = (
        fixture("google")
        .replace(b"<begin>1767225600</begin>", f"<begin>{begin}</begin>".encode())
        .replace(b"<end>1767311999</end>", f"<end>{end}</end>".encode())
    )
    with pytest.raises(ReportParseError):
        validate_report(parse(xml), registered_domain="acme.example")


def test_future_report_rejected() -> None:
    report = parse(fixture("google"))
    with pytest.raises(ReportParseError):
        validate_report(report, registered_domain="acme.example", now=BEGIN - timedelta(days=10))


# --- alignment rules


@pytest.mark.parametrize(
    ("auth", "header", "mode", "expected"),
    [
        ("acme.example", "acme.example", AlignmentMode.STRICT, True),
        ("mail.acme.example", "acme.example", AlignmentMode.STRICT, False),
        ("mail.acme.example", "acme.example", AlignmentMode.RELAXED, True),
        ("mail.acme.example", "acme.example", None, True),  # relaxed is the default
        ("acme.co.uk", "other.co.uk", AlignmentMode.RELAXED, False),  # public suffix aware
        ("a.acme.co.uk", "b.acme.co.uk", AlignmentMode.RELAXED, True),
        ("ACME.example.", "acme.example", AlignmentMode.STRICT, True),
        ("", "acme.example", AlignmentMode.RELAXED, False),
    ],
)
def test_alignment(auth: str, header: str, mode: AlignmentMode | None, expected: bool) -> None:
    assert is_aligned(auth, header, mode) is expected
