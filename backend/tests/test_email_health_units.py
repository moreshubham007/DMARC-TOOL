"""SPF lookup counting, DKIM key checks and sender naming (no database, fake DNS)."""

import base64

import pytest
from cryptography.hazmat.primitives.asymmetric import ed25519, rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from app.database.models.enums import DnsCheckStatus
from app.services import sender_names
from app.services.dns.dkim import check_dkim, is_valid_selector
from app.services.dns.resolver import LookupStatus, TxtLookup
from app.services.dns.spf import check_spf
from tests.helpers import FakeResolver


def _levels(outcome: object) -> list[str]:
    return [f.level for f in outcome.findings]  # type: ignore[attr-defined]


# --------------------------------------------------------------------------- SPF


def test_spf_counts_lookups_through_includes_and_redirect() -> None:
    r = FakeResolver()
    r.set("a.example", "v=spf1 include:esp.example mx ip4:192.0.2.0/24 -all", "google-site=x")
    r.set("esp.example", "v=spf1 include:_spf.esp.example a/24 ~all")
    r.set("_spf.esp.example", "v=spf1 redirect=_net.esp.example")
    r.set("_net.esp.example", "v=spf1 exists:%{i}.esp.example ip6:2001:db8::/32 -all")

    outcome = check_spf(r, "a.example")

    # include esp, mx, include _spf, a, redirect, exists = 6
    assert outcome.status == DnsCheckStatus.VALID
    assert outcome.detail == "Uses 6 of 10 DNS lookups."
    assert outcome.findings == ()


def test_spf_over_ten_lookups_fails_for_all_mail() -> None:
    r = FakeResolver()
    r.set("a.example", "v=spf1 " + " ".join(f"a:h{i}.example" for i in range(11)) + " -all")
    outcome = check_spf(r, "a.example")
    assert outcome.status == DnsCheckStatus.MALFORMED
    assert outcome.findings[0].level == "error"
    assert "needs 11 DNS lookups" in outcome.findings[0].message


def test_spf_close_to_the_limit_is_a_warning() -> None:
    r = FakeResolver()
    r.set("a.example", "v=spf1 " + " ".join(f"a:h{i}.example" for i in range(9)) + " -all")
    outcome = check_spf(r, "a.example")
    assert outcome.status == DnsCheckStatus.VALID and _levels(outcome) == ["warning"]


@pytest.mark.parametrize(
    ("record", "levels", "text"),
    [
        ("v=spf1 ip4:192.0.2.1 +all", ["error"], '"+all" lets every server'),
        ("v=spf1 ip4:192.0.2.1 all", ["error"], '"+all" lets every server'),
        ("v=spf1 ip4:192.0.2.1 ?all", ["warning"], '"?all"'),
        ("v=spf1 ip4:192.0.2.1", ["warning"], "does not end with"),
        ("v=spf1 ptr -all", ["warning"], "ptr"),
    ],
)
def test_spf_flags_risky_endings(record: str, levels: list[str], text: str) -> None:
    r = FakeResolver()
    r.set("a.example", record)
    outcome = check_spf(r, "a.example")
    assert _levels(outcome) == levels and text in outcome.findings[0].message


def test_spf_missing_duplicate_and_broken_records() -> None:
    r = FakeResolver()
    assert check_spf(r, "a.example").status == DnsCheckStatus.MISSING

    r.set("a.example", "v=spf1 -all", "v=spf1 mx -all")
    assert check_spf(r, "a.example").status == DnsCheckStatus.MULTIPLE

    r.set("a.example", "v=spf1 include:gone.example -all")
    outcome = check_spf(r, "a.example")
    assert outcome.status == DnsCheckStatus.MALFORMED
    assert "gone.example, which your record includes, has no SPF record" in (
        outcome.findings[0].message
    )

    r.set("a.example", "v=spf1 include:loop.example -all")
    r.set("loop.example", "v=spf1 include:a.example -all")
    assert "loops back" in check_spf(r, "a.example").findings[0].message

    r.set("a.example", "v=spf1 mx bogus:x -all")
    assert check_spf(r, "a.example").status == DnsCheckStatus.MALFORMED


def test_spf_nested_timeout_is_transient_not_a_verdict() -> None:
    r = FakeResolver()
    r.set("a.example", "v=spf1 include:slow.example -all")
    r.answers["slow.example"] = TxtLookup(LookupStatus.TIMEOUT, detail="timed out")
    outcome = check_spf(r, "a.example")
    assert outcome.status == DnsCheckStatus.TIMEOUT and outcome.findings == ()


# --------------------------------------------------------------------------- DKIM


def _rsa_p(bits: int) -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=bits).public_key()
    der = key.public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(der).decode()


def test_dkim_key_sizes() -> None:
    r = FakeResolver()
    r.set("s1._domainkey.a.example", f"v=DKIM1; k=rsa; p={_rsa_p(2048)}")
    good = check_dkim(r, "s1", "a.example")
    assert (good.status, good.detail, good.findings) == (
        DnsCheckStatus.VALID,
        "RSA 2048-bit key",
        (),
    )

    # Long keys arrive split into several strings with spaces in between.
    p = _rsa_p(1024)
    r.set("s2._domainkey.a.example", f"v=DKIM1; p={p[:100]} {p[100:]}")
    weak = check_dkim(r, "s2", "a.example")
    assert weak.detail == "RSA 1024-bit key" and _levels(weak) == ["warning"]

    tiny = rsa.RSAPublicNumbers(65537, (1 << 511) + 1).public_key()  # too small to generate
    der = tiny.public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    r.set("s3._domainkey.a.example", f"p={base64.b64encode(der).decode()}")
    assert _levels(check_dkim(r, "s3", "a.example")) == ["error"]


def test_dkim_other_key_problems() -> None:
    r = FakeResolver()
    assert check_dkim(r, "gone", "a.example").status == DnsCheckStatus.MISSING

    r.set("old._domainkey.a.example", "v=DKIM1; k=rsa; p=")
    revoked = check_dkim(r, "old", "a.example")
    assert revoked.detail == "Revoked key" and "revoked" in revoked.findings[0].message

    r.set("bad._domainkey.a.example", "v=DKIM1; p=bm90IGEga2V5")
    assert check_dkim(r, "bad", "a.example").status == DnsCheckStatus.MALFORMED

    ed = (
        ed25519.Ed25519PrivateKey.generate()
        .public_key()
        .public_bytes(Encoding.Raw, PublicFormat.Raw)
    )
    r.set("ed._domainkey.a.example", f"v=DKIM1; k=ed25519; t=y; p={base64.b64encode(ed).decode()}")
    testing = check_dkim(r, "ed", "a.example")
    assert testing.status == DnsCheckStatus.VALID and "testing mode" in testing.findings[0].message


@pytest.mark.parametrize("selector", ["s1", "google", "20230601", "k1.mail", "sel_2"])
def test_valid_selectors(selector: str) -> None:
    assert is_valid_selector(selector)


@pytest.mark.parametrize("selector", ["", "a b", "../x", "x" * 64, "-x", "a..b", "s1;"])
def test_selectors_from_reports_are_validated_before_dns(selector: str) -> None:
    assert not is_valid_selector(selector)


# --------------------------------------------------------------------------- sender names


def test_names_a_forward_confirmed_sender() -> None:
    r = FakeResolver(ptr={"198.51.100.7": "o1.ptr123.sendgrid.net"})
    r.addresses["o1.ptr123.sendgrid.net"] = {"198.51.100.7"}
    assert sender_names.identify(r, "198.51.100.7") == (
        "o1.ptr123.sendgrid.net",
        "Twilio SendGrid",
        "Marketing",
    )


def test_does_not_trust_a_ptr_that_does_not_point_back() -> None:
    # Anyone controlling an IP's reverse zone can claim to be Google.
    r = FakeResolver(ptr={"203.0.113.9": "mail-sor-f41.google.com"})
    r.addresses["mail-sor-f41.google.com"] = {"209.85.220.41"}
    assert sender_names.identify(r, "203.0.113.9") == (None, None, None)
    assert sender_names.identify(FakeResolver(), "203.0.113.9") == (None, None, None)


def test_unknown_senders_are_named_by_base_domain_and_ipv6_matches() -> None:
    r = FakeResolver(ptr={"2001:db8::25": "mx2.smallbiz-example.co.uk"})
    r.addresses["mx2.smallbiz-example.co.uk"] = {"2001:0db8:0:0::25"}
    assert sender_names.identify(r, "2001:db8::25") == (
        "mx2.smallbiz-example.co.uk",
        "smallbiz-example.co.uk",
        None,
    )
