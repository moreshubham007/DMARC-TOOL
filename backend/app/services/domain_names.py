"""Domain name validation and normalization (lowercase IDNA A-label form)."""

import ipaddress
import re

import idna

from app.services.errors import ValidationError

_LDH_LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
MAX_DOMAIN_LENGTH = 253


def normalize_domain(raw: str) -> str:
    """Return the canonical form of a user-supplied domain or raise ValidationError.

    - trims whitespace and a single trailing dot
    - converts Unicode (IDN) names to their ASCII A-label form (IDNA 2008 / UTS 46)
    - lowercases
    - rejects IP addresses, URLs, wildcards, underscore labels and single-label names
    """
    if not isinstance(raw, str):
        raise ValidationError("Domain must be text.")
    value = raw.strip()
    if value.endswith("."):
        value = value[:-1]
    if not value:
        raise ValidationError("Enter a domain name.")
    if any(ch in value for ch in "/:@ *_") or "\\" in value:
        raise ValidationError(
            "Enter a bare domain name such as example.com (no URL, email or wildcard)."
        )
    if _is_ip_address(value):
        raise ValidationError("IP addresses are not domain names.")

    try:
        ascii_name = idna.encode(value, uts46=True, transitional=False).decode("ascii")
    except idna.IDNAError as exc:
        raise ValidationError("Domain name contains invalid characters.") from exc

    ascii_name = ascii_name.lower()
    if len(ascii_name) > MAX_DOMAIN_LENGTH:
        raise ValidationError("Domain name is too long.")

    labels = ascii_name.split(".")
    if len(labels) < 2:
        raise ValidationError("Enter a fully qualified domain such as example.com.")
    for label in labels:
        if not _LDH_LABEL.match(label):
            raise ValidationError("Domain name contains an invalid label.")
    if labels[-1].isdigit():
        raise ValidationError("Top-level domain cannot be numeric.")
    return ascii_name


def _is_ip_address(value: str) -> bool:
    try:
        ipaddress.ip_address(value.strip("[]"))
    except ValueError:
        return False
    return True
