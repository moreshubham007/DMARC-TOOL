"""Reporting address tokens.

Each reporting endpoint gets an unguessable token, used in its address:

    <local_part>+<token>@<reporting_domain>

The token is derived as HMAC-SHA256(REPORTING_TOKEN_SECRET, endpoint_id), truncated to
160 bits and base32-encoded (lowercase, 32 chars). Consequences:

- The database stores only SHA-256(token) (`recipient_token_hash`), never the token.
- The address can be re-displayed on the setup page without storing it.
- Rotation creates a new endpoint (new id), so the new token is unrelated to the old one;
  the old endpoint is revoked and its hash no longer resolves.
- Lowercase base32 survives mail systems that change the case of the local part.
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
