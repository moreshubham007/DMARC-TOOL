"""DKIM public key check (RFC 6376 3.6.1) for one selector.

Selectors come from the customer's aggregate reports, so they need no typing in; they
are still reporter-supplied text and are validated before being put into a DNS name.
"""

import base64
import binascii
import re

from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.serialization import load_der_public_key, load_pem_public_key

from app.database.models.enums import DnsCheckStatus, DnsCheckType
from app.services.dns.checks import DnsCheckOutcome, Finding
from app.services.dns.resolver import LookupStatus, TxtResolver

_LABEL = r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?"
_SELECTOR = re.compile(rf"^{_LABEL}(?:\.{_LABEL})*$")


def is_valid_selector(selector: str) -> bool:
    return len(selector) <= 63 and bool(_SELECTOR.match(selector))


def dkim_query_name(selector: str, domain: str) -> str:
    return f"{selector}._domainkey.{domain}"


def _tags(txt: str) -> dict[str, str]:
    tags: dict[str, str] = {}
    for part in txt.split(";"):
        name, sep, value = part.partition("=")
        if sep:
            tags.setdefault(name.strip().lower(), "".join(value.split()))
    return tags


def rsa_key_bits(p: str) -> int | None:
    """Size of a base64 RSA key in SubjectPublicKeyInfo (usual) or bare PKCS#1 form."""
    try:
        der = base64.b64decode(p, validate=True)
    except (binascii.Error, ValueError):
        return None
    try:
        key = load_der_public_key(der)
    except ValueError:
        pem = f"-----BEGIN RSA PUBLIC KEY-----\n{p}\n-----END RSA PUBLIC KEY-----\n"
        try:
            key = load_pem_public_key(pem.encode())
        except ValueError:
            return None
    return key.key_size if isinstance(key, RSAPublicKey) else None


def check_dkim(resolver: TxtResolver, selector: str, domain: str) -> DnsCheckOutcome:
    name = dkim_query_name(selector, domain)
    lookup = resolver.lookup_txt(name)
    if lookup.status == LookupStatus.TIMEOUT:
        return DnsCheckOutcome(
            DnsCheckType.DKIM, name, DnsCheckStatus.TIMEOUT, detail=lookup.detail
        )
    if lookup.status == LookupStatus.ERROR:
        return DnsCheckOutcome(DnsCheckType.DKIM, name, DnsCheckStatus.ERROR, detail=lookup.detail)
    candidates = [r for r in lookup.records if "p=" in r.replace(" ", "")]
    if not candidates:
        return DnsCheckOutcome(
            DnsCheckType.DKIM,
            name,
            DnsCheckStatus.MISSING,
            detail="No DKIM key.",
            findings=(
                Finding(
                    "error",
                    f'No key is published for selector "{selector}", so mail signed with it '
                    "fails DKIM. Publish the key your sending service gives you, or stop "
                    "signing with this selector.",
                ),
            ),
        )
    if len(candidates) > 1:
        return DnsCheckOutcome(
            DnsCheckType.DKIM,
            name,
            DnsCheckStatus.MULTIPLE,
            value="\n".join(candidates),
            detail="More than one DKIM key.",
            findings=(Finding("error", f'Selector "{selector}" has more than one key; keep one.'),),
        )

    record = candidates[0]
    tags = _tags(record)
    if tags.get("v", "DKIM1") != "DKIM1":
        return DnsCheckOutcome(
            DnsCheckType.DKIM,
            name,
            DnsCheckStatus.MALFORMED,
            value=record,
            detail="v= must be DKIM1.",
            findings=(Finding("error", f'The key for "{selector}" has an invalid v= tag.'),),
        )
    key_type = tags.get("k", "rsa").lower()
    findings: list[Finding] = []
    detail = f"{key_type.upper()} key"
    if not tags.get("p"):
        findings.append(
            Finding(
                "error",
                f'The key for "{selector}" is revoked (empty p=), so mail signed with it fails '
                "DKIM. Stop signing with this selector or publish a new key.",
            )
        )
        detail = "Revoked key"
    elif key_type == "rsa":
        bits = rsa_key_bits(tags["p"])
        if bits is None:
            return DnsCheckOutcome(
                DnsCheckType.DKIM,
                name,
                DnsCheckStatus.MALFORMED,
                value=record,
                detail="The key could not be read.",
                findings=(Finding("error", f'The key for "{selector}" is not a valid RSA key.'),),
            )
        detail = f"RSA {bits}-bit key"
        if bits < 1024:
            findings.append(
                Finding(
                    "error",
                    f'The key for "{selector}" is only {bits} bits; receivers ignore keys under '
                    "1024 bits, so DKIM fails. Rotate to a 2048-bit key.",
                )
            )
        elif bits < 2048:
            findings.append(
                Finding(
                    "warning",
                    f'The key for "{selector}" is {bits} bits. Rotate to a 2048-bit key: '
                    "1024-bit keys are considered weak.",
                )
            )
    elif key_type != "ed25519":
        findings.append(Finding("warning", f'Unknown key type k={key_type} for "{selector}".'))
    if "y" in tags.get("t", "").split(":"):
        findings.append(
            Finding(
                "warning",
                f'Selector "{selector}" is in testing mode (t=y): receivers may treat your '
                "signed mail as unsigned. Remove t=y once DKIM works.",
            )
        )
    return DnsCheckOutcome(
        DnsCheckType.DKIM,
        name,
        DnsCheckStatus.VALID,
        value=record,
        detail=detail,
        findings=tuple(findings),
    )
