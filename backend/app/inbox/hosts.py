"""SSRF guard for the mail servers customers type in.

Without it our workers would connect wherever a customer points them: the database, Redis,
the cloud metadata service, other machines on the private network. So:
- only the TLS mail ports are allowed (IMAP 993, SMTP 465 and 587);
- the name must resolve, and every address it resolves to must be public;
- callers connect to an address returned here instead of resolving the name again, so a
  DNS answer that changes between the check and the connection cannot redirect it.
"""

import ipaddress
import socket
from collections.abc import Callable, Collection

from app.services.domain_names import normalize_domain
from app.services.errors import ValidationError

IMAP_PORTS = frozenset({993})
SMTP_PORTS = frozenset({465, 587})

Resolve = Callable[[str, int], list[str]]


def _resolve(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])  # drop an IPv6 zone index
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def public_addresses(
    host: str, port: int, allowed_ports: Collection[int], *, resolve: Resolve = _resolve
) -> tuple[str, list[str]]:
    """Return the normalized host name and its addresses, or raise ValidationError."""
    try:
        name = normalize_domain(host)  # rejects IP addresses, URLs and single-label names
    except ValidationError as exc:
        raise ValidationError(
            "Enter the server's name, such as imap.example.com (not an IP address or a URL)."
        ) from exc
    if port not in allowed_ports:
        ports = " or ".join(str(p) for p in sorted(allowed_ports))
        raise ValidationError(f"Use port {ports}; only encrypted (TLS) connections are allowed.")
    try:
        addresses = resolve(name, port)
    except (OSError, UnicodeError) as exc:  # socket.gaierror is an OSError
        raise ValidationError(f"{name} could not be found. Check the server name.") from exc
    if not addresses:
        raise ValidationError(f"{name} could not be found. Check the server name.")
    if not all(is_public(a) for a in addresses):
        raise ValidationError(
            f"{name} points to a private or reserved network address, which is not allowed."
        )
    return name, addresses


def connect_any(addresses: list[str], port: int, timeout: float | None) -> socket.socket:
    """A TCP connection to the first reachable address that public_addresses() returned."""
    error = OSError("no address to connect to")
    for address in addresses:
        try:
            return socket.create_connection((address, port), timeout)
        except OSError as exc:
            error = exc
    raise error
