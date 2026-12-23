"""SPF record check (RFC 7208): one record, known terms, and at most 10 DNS lookups.

Going over 10 lookups (counted through every include:) is the most common SPF failure
nobody notices: receivers stop with a permanent error and SPF fails for all mail. Only
TXT lookups are needed to count, so the check never resolves a, mx or exists targets.
"""

from app.database.models.enums import DnsCheckStatus, DnsCheckType
from app.services.dns.checks import DnsCheckOutcome, Finding
from app.services.dns.resolver import LookupStatus, TxtResolver

MAX_LOOKUPS = 10
_MAX_DEPTH = 10
_MECHANISMS = {"all", "include", "a", "mx", "ptr", "ip4", "ip6", "exists"}
_COUNTED = {"include", "a", "mx", "ptr", "exists"}  # each costs one lookup, as does redirect=


def is_spf_record(txt: str) -> bool:
    value = txt.strip().lower()
    return value == "v=spf1" or value.startswith("v=spf1 ")


class _Unreachable(Exception):
    """A nested lookup timed out or failed: the count would be wrong, so try again later."""

    def __init__(self, status: DnsCheckStatus, detail: str) -> None:
        self.status, self.detail = status, detail


class _Walk:
    def __init__(self, resolver: TxtResolver) -> None:
        self.resolver = resolver
        self.lookups = 0
        self.errors: list[str] = []  # SPF evaluation ends in permerror
        self.warnings: list[str] = []
        self.risks: list[str] = []  # valid, but dangerous
        self.seen: set[str] = set()

    def record(self, txt: str, domain: str, depth: int, top: bool) -> None:
        redirect = None
        has_all = False
        for term in txt.split()[1:]:
            name, eq, value = term.partition("=")
            if eq and ":" not in name and "/" not in name:  # a modifier: name=value
                if name.lower() == "redirect":
                    redirect = value
                continue  # exp= and unknown modifiers are ignored (RFC 7208 6)
            qualifier = term[0] if term[0] in "+-~?" else "+"
            mechanism, _, target = term.lstrip("+-~?").partition(":")
            mechanism = mechanism.split("/")[0].lower()
            if mechanism not in _MECHANISMS:
                self.errors.append(f'"{term}" in {domain} is not a valid SPF term.')
                continue
            if mechanism in _COUNTED:
                self.lookups += 1
            if mechanism == "ptr":
                self.warnings.append(
                    f"{domain} uses ptr, which is slow and deprecated; some receivers skip it."
                )
            elif mechanism == "all":
                has_all = True
                if top and qualifier == "+":
                    self.risks.append(
                        '"+all" lets every server on the internet send as you. '
                        'Use "~all" or "-all".'
                    )
                elif top and qualifier == "?":
                    self.warnings.append(
                        '"?all" treats unlisted servers as neutral. Use "~all" or "-all".'
                    )
            elif mechanism == "include":
                self.include(target, depth)
        if redirect and not has_all:  # redirect= is ignored when "all" is present
            self.lookups += 1
            self.include(redirect, depth, top=top)
        elif top and not has_all:
            self.warnings.append(
                'The record does not end with "~all" or "-all", so mail from servers you did '
                "not list is not marked as failing SPF."
            )

    def include(self, target: str, depth: int, *, top: bool = False) -> None:
        target = target.strip().rstrip(".").lower()
        if not target or "%" in target:  # empty, or a macro we cannot expand without a message
            return
        if depth >= _MAX_DEPTH or target in self.seen:
            self.errors.append(f"include:{target} loops back on itself.")
            return
        self.seen.add(target)
        lookup = self.resolver.lookup_txt(target)
        if lookup.status == LookupStatus.TIMEOUT:
            raise _Unreachable(DnsCheckStatus.TIMEOUT, f"Looking up {target} timed out.")
        if lookup.status == LookupStatus.ERROR:
            raise _Unreachable(DnsCheckStatus.ERROR, f"Looking up {target} failed.")
        records = [r for r in lookup.records if is_spf_record(r)]
        if len(records) != 1:
            problem = "no SPF record" if not records else "more than one SPF record"
            self.errors.append(f"{target}, which your record includes, has {problem}.")
            return
        self.record(records[0], target, depth + 1, top)


def check_spf(resolver: TxtResolver, domain: str) -> DnsCheckOutcome:
    lookup = resolver.lookup_txt(domain)
    if lookup.status in (LookupStatus.TIMEOUT, LookupStatus.ERROR):
        status = (
            DnsCheckStatus.TIMEOUT
            if lookup.status == LookupStatus.TIMEOUT
            else DnsCheckStatus.ERROR
        )
        return DnsCheckOutcome(DnsCheckType.SPF, domain, status, detail=lookup.detail)
    records = [r for r in lookup.records if is_spf_record(r)]
    if not records:
        return DnsCheckOutcome(
            DnsCheckType.SPF,
            domain,
            DnsCheckStatus.MISSING,
            detail="No SPF record.",
            findings=(
                Finding(
                    "error",
                    f"{domain} has no SPF record, so receivers cannot tell which servers may "
                    "send as it. Publish one listing every service that sends your mail.",
                ),
            ),
        )
    if len(records) > 1:
        return DnsCheckOutcome(
            DnsCheckType.SPF,
            domain,
            DnsCheckStatus.MULTIPLE,
            value="\n".join(records),
            detail="More than one SPF record.",
            findings=(
                Finding(
                    "error",
                    "There is more than one SPF record, so SPF fails for all your mail. "
                    "Merge them into a single record.",
                ),
            ),
        )

    walk = _Walk(resolver)
    walk.seen.add(domain)
    try:
        walk.record(records[0], domain, 0, top=True)
    except _Unreachable as exc:
        return DnsCheckOutcome(DnsCheckType.SPF, domain, exc.status, records[0], exc.detail)

    findings = [Finding("error", m) for m in walk.errors + walk.risks]
    if walk.lookups > MAX_LOOKUPS:
        walk.errors.append("too many lookups")
        findings.insert(
            0,
            Finding(
                "error",
                f"Your record needs {walk.lookups} DNS lookups, but receivers stop at "
                f"{MAX_LOOKUPS}, so SPF fails for all your mail. Remove includes for services "
                "you no longer use, or replace some with ip4:/ip6: ranges.",
            ),
        )
    elif walk.lookups >= MAX_LOOKUPS - 2:
        findings.append(
            Finding(
                "warning",
                f"Your record uses {walk.lookups} of {MAX_LOOKUPS} DNS lookups; one or two more "
                "services will break SPF.",
            )
        )
    findings += [Finding("warning", m) for m in walk.warnings]
    return DnsCheckOutcome(
        DnsCheckType.SPF,
        domain,
        DnsCheckStatus.MALFORMED if walk.errors else DnsCheckStatus.VALID,
        value=records[0],
        detail=f"Uses {walk.lookups} of {MAX_LOOKUPS} DNS lookups.",
        findings=tuple(findings),
    )
