"""Reporting addresses.

Every customer publishes the same shared address:

    <local_part>@<reporting_domain>

The owning organization is resolved from the domain inside each report, gated on
DNS-verified ownership (see app/ingestion/domain_owner.py), not from the address.

The per-endpoint token below is retained because addresses handed out before the
shared-address change are still published in customer DNS and must keep resolving;
`is_shared_address` therefore accepts and ignores a `+tag`. The token is derived as
HMAC-SHA256(REPORTING_TOKEN_SECRET, endpoint_id), truncated to 160 bits and
base32-encoded (lowercase, 32 chars); only SHA-256(token) is ever stored.
"""

import base64
import hashlib
import hmac
import re
import uuid

TOKEN_LENGTH = 32  # 160 bits of base32
_TOKEN_RE = re.compile(r"^[a-z2-7]{32}$")
_DERIVATION_CONTEXT = b"dmarc-reporting-endpoint:v1:"


def derive_token(secret: bytes, endpoint_id: uuid.UUID) -> str:
    if len(secret) < 32:
        raise ValueError("reporting token secret must be at least 32 bytes")
    digest = hmac.new(secret, _DERIVATION_CONTEXT + endpoint_id.bytes, hashlib.sha256).digest()
    return base64.b32encode(digest[:20]).decode("ascii").lower()


def hash_token(token: str) -> str:
    """Hex SHA-256 used for storage and lookup. Accepts only well-formed tokens."""
    if not is_valid_token(token):
        raise ValueError("malformed reporting token")
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def is_valid_token(token: str) -> bool:
    return bool(_TOKEN_RE.match(token))


def build_address(token: str, local_part: str, reporting_domain: str) -> str:
    return f"{local_part}+{token}@{reporting_domain}"


def shared_address(local_part: str, reporting_domain: str) -> str:
    """The single address every customer publishes in their rua."""
    return f"{local_part}@{reporting_domain}"


def is_shared_address(address: str, local_part: str, reporting_domain: str) -> bool:
    """True if `address` is our shared reporting address.

    Tolerates a display name, angle brackets, case and a trailing root dot. A
    `+tag` is accepted and ignored so addresses issued before the shared-address
    change still reach the mailbox.
    """
    value = address.strip()
    if "<" in value and value.endswith(">"):
        value = value[value.rindex("<") + 1 : -1]
    local, sep, domain = value.strip().lower().rpartition("@")
    if not sep or domain.rstrip(".") != reporting_domain.lower():
        return False
    return local.partition("+")[0] == local_part.lower()


def extract_token(address: str, local_part: str, reporting_domain: str) -> str | None:
    """Return the token from an address of the form local+token@domain, else None.

    Comparison is case-insensitive; a display-name or angle brackets are tolerated.
    """
    value = address.strip()
    if "<" in value and value.endswith(">"):
        value = value[value.rindex("<") + 1 : -1]
    value = value.strip().lower()
    local, sep, domain = value.rpartition("@")
    if not sep or domain.rstrip(".") != reporting_domain.lower():
        return None
    prefix = f"{local_part.lower()}+"
    if not local.startswith(prefix):
        return None
    token = local[len(prefix) :]
    return token if is_valid_token(token) else None
