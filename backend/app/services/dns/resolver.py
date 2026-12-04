"""TXT lookups with distinct outcomes for missing, timed-out and failed queries."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

import dns.exception
import dns.resolver


class LookupStatus(StrEnum):
    FOUND = "found"
    NOT_FOUND = "not_found"  # NXDOMAIN or no TXT records at the name
    TIMEOUT = "timeout"  # transient: retry later
    ERROR = "error"  # SERVFAIL / no reachable nameserver / other DNS failure


@dataclass(frozen=True)
class TxtLookup:
    status: LookupStatus
    records: tuple[str, ...] = ()
    detail: str | None = None


class TxtResolver(Protocol):
    def lookup_txt(self, name: str) -> TxtLookup: ...


class DnsPythonResolver:
    """Production resolver. Never modifies DNS; read-only TXT queries."""

    def __init__(self, timeout_seconds: float, nameservers: list[str] | None = None) -> None:
        self._resolver = dns.resolver.Resolver(configure=nameservers is None)
        if nameservers is not None:
            self._resolver.nameservers = nameservers
        self._resolver.lifetime = timeout_seconds
        self._resolver.timeout = min(timeout_seconds, 2.0)

    def lookup_txt(self, name: str) -> TxtLookup:
        try:
            answer = self._resolver.resolve(name, "TXT", search=False)
        except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
            return TxtLookup(LookupStatus.NOT_FOUND)
        except dns.exception.Timeout:
            return TxtLookup(LookupStatus.TIMEOUT, detail="DNS query timed out")
        except dns.resolver.NoNameservers:
            return TxtLookup(LookupStatus.ERROR, detail="No nameserver answered (SERVFAIL)")
        except dns.exception.DNSException as exc:
            return TxtLookup(LookupStatus.ERROR, detail=f"DNS error: {type(exc).__name__}")

        records = tuple(
            b"".join(rdata.strings).decode("utf-8", errors="replace") for rdata in answer
        )
        return TxtLookup(LookupStatus.FOUND, records)
