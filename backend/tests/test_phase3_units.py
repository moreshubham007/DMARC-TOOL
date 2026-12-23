"""Phase 3 pure logic: domain normalization, tokens, DMARC parsing, DNS outcomes,
setup instructions. No database or network."""

import uuid

import dns.exception
import dns.resolver
import pytest

from app.database.models.enums import AlignmentMode, DmarcPolicy, DnsCheckStatus
from app.services import reporting_tokens as tokens
from app.services.dns.checks import check_dmarc, check_report_authorization
from app.services.dns.dmarc_record import DmarcSyntaxError, parse_dmarc_record
from app.services.dns.instructions import Publisher, build_dmarc_instruction, suggest_dmarc_record
from app.services.dns.resolver import DnsPythonResolver, LookupStatus, TxtLookup
from app.services.domain_names import normalize_domain
from app.services.errors import ValidationError
from tests.helpers import FakeResolver

SECRET = b"x" * 32
REPORTING = "reports.test.example"


# --- domain normalization


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Example.COM", "example.com"),
        ("  example.com.  ", "example.com"),
        ("mail.Example.co.uk", "mail.example.co.uk"),
        ("bücher.example", "xn--bcher-kva.example"),
        ("xn--bcher-kva.example", "xn--bcher-kva.example"),
    ],
)
def test_normalize_domain_valid(raw: str, expected: str) -> None:
    assert normalize_domain(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "localhost",
        "https://example.com",
        "user@example.com",
        "*.example.com",
        "_dmarc.example.com",
        "192.0.2.1",
        "[2001:db8::1]",
        "-bad.example",
        "bad-.example",
        "a..example",
        "example.123",
        "a" * 64 + ".example",
        ("a" * 60 + ".") * 5 + "com",
    ],
)
def test_normalize_domain_rejects(raw: str) -> None:
    with pytest.raises(ValidationError):
        normalize_domain(raw)


# --- reporting tokens


def test_token_is_deterministic_unguessable_and_well_formed() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    token = tokens.derive_token(SECRET, a)
    assert token == tokens.derive_token(SECRET, a)
    assert token != tokens.derive_token(SECRET, b)
    assert token != tokens.derive_token(b"y" * 32, a)  # depends on the secret
    assert tokens.is_valid_token(token) and len(token) == 32


def test_short_secret_rejected() -> None:
    with pytest.raises(ValueError):
        tokens.derive_token(b"short", uuid.uuid4())


def test_hash_only_accepts_tokens() -> None:
    token = tokens.derive_token(SECRET, uuid.uuid4())
    assert len(tokens.hash_token(token)) == 64
    with pytest.raises(ValueError):
        tokens.hash_token("not a token")


def test_address_round_trip_and_case_insensitivity() -> None:
    token = tokens.derive_token(SECRET, uuid.uuid4())
    address = tokens.build_address(token, "reports", REPORTING)
    assert address == f"reports+{token}@{REPORTING}"
    assert tokens.extract_token(address, "reports", REPORTING) == token
    assert tokens.extract_token(address.upper(), "reports", REPORTING) == token
    assert tokens.extract_token(f"DMARC <{address}>", "reports", REPORTING) == token


@pytest.mark.parametrize(
    "address",
    [
        "reports+abc@reports.test.example",  # malformed token
        "reports@reports.test.example",  # no token
        "other+" + "a" * 32 + "@reports.test.example",  # wrong local part
        "reports+" + "a" * 32 + "@evil.example",  # wrong domain
        "",
    ],
)
def test_extract_token_rejects(address: str) -> None:
    assert tokens.extract_token(address, "reports", REPORTING) is None


# --- DMARC record parsing


def test_parse_full_record() -> None:
    record = parse_dmarc_record(
        "v=DMARC1; p=reject; sp=quarantine; pct=50; adkim=s; aspf=r; "
        "rua=mailto:a@x.example,mailto:b@y.example!10m; ruf=mailto:f@x.example; fo=1"
    )
    assert record.policy == DmarcPolicy.REJECT
    assert record.subdomain_policy == DmarcPolicy.QUARANTINE
    assert record.pct == 50
    assert record.adkim == AlignmentMode.STRICT and record.aspf == AlignmentMode.RELAXED
    assert record.rua_addresses() == ["a@x.example", "b@y.example"]
    assert record.rua[1].size_limit == "10m"
    assert record.warnings == ()


def test_missing_p_with_rua_is_treated_as_none() -> None:
    record = parse_dmarc_record("v=DMARC1; rua=mailto:a@x.example")
    assert record.policy == DmarcPolicy.NONE
    assert record.warnings


@pytest.mark.parametrize(
    "txt",
    [
        "v=spf1 -all",
        "v=DMARC1",  # no p, no rua
        "v=DMARC1; p=block",
        "v=DMARC1; p=none; p=reject",
        "v=DMARC1; p=none; pct=150",
        "v=DMARC1; p=none; adkim=x",
        "v=DMARC1; p=none; rua=reports@x.example",  # missing mailto:
        "v=DMARC1; p=none; garbage",
    ],
)
def test_malformed_records(txt: str) -> None:
    with pytest.raises(DmarcSyntaxError):
        parse_dmarc_record(txt)


def test_unknown_tag_is_a_warning_not_an_error() -> None:
    assert parse_dmarc_record("v=DMARC1; p=none; foo=bar").warnings


# --- DNS outcomes


def test_check_dmarc_outcomes() -> None:
    r = FakeResolver()
    assert check_dmarc(r, "a.example").status == DnsCheckStatus.MISSING

    r.set("_dmarc.a.example", "v=spf1 -all")
    assert check_dmarc(r, "a.example").status == DnsCheckStatus.MISSING

    r.set("_dmarc.a.example", "v=DMARC1; p=none", "v=DMARC1; p=reject")
    assert check_dmarc(r, "a.example").status == DnsCheckStatus.MULTIPLE

    r.set("_dmarc.a.example", "v=DMARC1; p=bogus")
    assert check_dmarc(r, "a.example").status == DnsCheckStatus.MALFORMED

    r.set("_dmarc.a.example", "unrelated", "v=DMARC1; p=quarantine")
    outcome = check_dmarc(r, "a.example")
    assert outcome.status == DnsCheckStatus.VALID
    assert outcome.record is not None and outcome.record.policy == DmarcPolicy.QUARANTINE

    r.answers["_dmarc.a.example"] = TxtLookup(LookupStatus.TIMEOUT)
    assert check_dmarc(r, "a.example").status == DnsCheckStatus.TIMEOUT
    r.answers["_dmarc.a.example"] = TxtLookup(LookupStatus.ERROR)
    assert check_dmarc(r, "a.example").status == DnsCheckStatus.ERROR


def test_authorization_check_queries_reporting_domain_zone() -> None:
    r = FakeResolver()
    name = f"a.example._report._dmarc.{REPORTING}"
    assert check_report_authorization(r, "a.example", REPORTING).status == DnsCheckStatus.MISSING
    assert r.queried == [name]
    r.set(name, "v=DMARC1")
    assert check_report_authorization(r, "a.example", REPORTING).status == DnsCheckStatus.VALID
    r.set(name, "something else")
    assert check_report_authorization(r, "a.example", REPORTING).status == DnsCheckStatus.MALFORMED


@pytest.mark.parametrize(
    ("exc", "status"),
    [
        (dns.resolver.NXDOMAIN(), LookupStatus.NOT_FOUND),
        (dns.resolver.NoAnswer(), LookupStatus.NOT_FOUND),
        (dns.resolver.LifetimeTimeout(timeout=1.0, errors={}), LookupStatus.TIMEOUT),
        (dns.resolver.NoNameservers(), LookupStatus.ERROR),
        (dns.exception.DNSException(), LookupStatus.ERROR),
    ],
)
def test_dnspython_errors_are_classified(
    monkeypatch: pytest.MonkeyPatch, exc: Exception, status: LookupStatus
) -> None:
    resolver = DnsPythonResolver(timeout_seconds=1, nameservers=["192.0.2.53"])

    def fail(*args: object, **kwargs: object) -> None:
        raise exc

    monkeypatch.setattr(resolver._resolver, "resolve", fail)
    assert resolver.lookup_txt("_dmarc.a.example").status == status


# --- setup instructions (plan §6.2 safety rules)

OUR = f"reports+{'a' * 32}@{REPORTING}"


def test_suggestion_for_missing_record_uses_reject_template() -> None:
    value, configured = suggest_dmarc_record(None, OUR, (REPORTING,))
    assert value == (f"v=DMARC1; p=reject; pct=100; rua=mailto:{OUR}; ri=86400; aspf=s; adkim=s")
    assert parse_dmarc_record(value).policy == "reject"  # the suggestion itself is valid
    assert not configured


def test_suggestion_never_changes_policy_and_keeps_existing_rua() -> None:
    record = parse_dmarc_record(
        "v=DMARC1; p=reject; sp=reject; pct=100; rua=mailto:sec@cust.example"
    )
    value, configured = suggest_dmarc_record(record, OUR, (REPORTING,))
    assert value == (
        f"v=DMARC1; p=reject; sp=reject; pct=100; rua=mailto:sec@cust.example,mailto:{OUR}"
    )
    assert not configured


def test_suggestion_adds_rua_after_p_when_absent() -> None:
    record = parse_dmarc_record("v=DMARC1; p=quarantine; adkim=s")
    value, _ = suggest_dmarc_record(record, OUR, (REPORTING,))
    assert value == f"v=DMARC1; p=quarantine; rua=mailto:{OUR}; adkim=s"


def test_suggestion_replaces_our_stale_address_after_rotation() -> None:
    stale = f"reports+{'b' * 32}@{REPORTING}"
    record = parse_dmarc_record(f"v=DMARC1; p=none; rua=mailto:x@cust.example,mailto:{stale}")
    value, _ = suggest_dmarc_record(record, OUR, (REPORTING,))
    assert stale not in value and OUR in value and "x@cust.example" in value


def test_already_configured_record_is_unchanged() -> None:
    raw = f"v=DMARC1; p=reject; rua=mailto:{OUR.upper()}"
    value, configured = suggest_dmarc_record(parse_dmarc_record(raw), OUR, (REPORTING,))
    assert configured and value == raw


def test_no_replacement_suggested_for_invalid_or_unreadable_records() -> None:
    r = FakeResolver()
    r.set("_dmarc.a.example", "v=DMARC1; p=reject", "v=DMARC1; p=none")
    instruction, _ = build_dmarc_instruction(check_dmarc(r, "a.example"), OUR, (REPORTING,))
    assert instruction.value is None and instruction.publisher == Publisher.CUSTOMER

    r.answers["_dmarc.a.example"] = TxtLookup(LookupStatus.TIMEOUT)
    instruction, _ = build_dmarc_instruction(check_dmarc(r, "a.example"), OUR, (REPORTING,))
    assert instruction.value is None
