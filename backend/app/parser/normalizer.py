"""Map parsedmarc output to the application-owned model (app/parser/schemas.py).

Notes on parsedmarc output that matter here:
- Its begin/end dates are *local-time* strings. The report period is therefore taken
  from the XML's own epoch seconds (passed in by the adapter), always as UTC.
- It reports a missing DKIM selector as the string "none"; stored as NULL.
- Alignment is computed here (not taken from parsedmarc) so the rules are ours and
  tested: relaxed = same organizational domain (Public Suffix List), strict = exact.
"""

import ipaddress
from datetime import UTC, datetime
from enum import StrEnum
from functools import lru_cache
from typing import Any, TypeVar

from publicsuffixlist import PublicSuffixList

from app.database.models.enums import (
    AlignmentMode,
    AuthMethod,
    AuthResultValue,
    Disposition,
    DmarcPolicy,
    PolicyEvalResult,
    SpfScope,
)
from app.parser.adapter import ParseErrorCode, ReportParseError
from app.parser.schemas import NormalizedAuthResult, NormalizedRecord, NormalizedReport

RFC9990_NAMESPACE = "urn:ietf:params:xml:ns:dmarc-2.0"
_E = TypeVar("_E", bound=StrEnum)
# Non-standard spellings seen from some reporters.
_RESULT_ALIASES = {"hardfail": "fail", "": "none"}


@lru_cache(maxsize=1)
def _psl() -> PublicSuffixList:
    return PublicSuffixList()  # bundled list; no network


def organizational_domain(domain: str) -> str:
    return _psl().privatesuffix(domain) or domain


def is_aligned(auth_domain: str, header_from: str, mode: AlignmentMode | None) -> bool:
    a, h = auth_domain.lower().rstrip("."), header_from.lower().rstrip(".")
    if not a or not h:
        return False
    if mode == AlignmentMode.STRICT:
        return a == h
    return organizational_domain(a) == organizational_domain(h)  # relaxed (default)


def _invalid(message: str) -> ReportParseError:
    return ReportParseError(ParseErrorCode.VALIDATION_FAILED, message)


def _text(value: Any, max_length: int) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text[:max_length] or None


def _domain(value: Any) -> str | None:
    text = _text(value, 300)
    return text.lower().rstrip(".") if text else None


def _enum(
    cls: type[_E], value: Any, field: str, aliases: dict[str, str] | None = None
) -> _E | None:
    if value is None:
        return None
    raw = str(value).strip().lower()
    raw = (aliases or {}).get(raw, raw)
    if raw == "":
        return None
    try:
        return cls(raw)
    except ValueError:
        raise _invalid(f"unsupported {field} value {raw!r}") from None


def _required_enum(cls: type[_E], value: Any, field: str) -> _E:
    result = _enum(cls, value, field)
    if result is None:
        raise _invalid(f"missing {field}")
    return result


def _pct(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(str(value).strip())
    except ValueError:
        raise _invalid(f"invalid pct {value!r}") from None


def _auth_results(
    raw: dict[str, Any], header_from: str, adkim: AlignmentMode | None, aspf: AlignmentMode | None
) -> tuple[NormalizedAuthResult, ...]:
    results: list[NormalizedAuthResult] = []
    for item in raw.get("dkim") or []:
        domain = _domain(item.get("domain")) or ""
        selector = _text(item.get("selector"), 255)
        results.append(
            NormalizedAuthResult(
                method=AuthMethod.DKIM,
                domain=domain,
                result=_required_enum_alias(item.get("result"), "dkim result"),
                selector=None if selector in (None, "none") else selector,
                human_result=_text(item.get("human_result"), 255),
                aligned=is_aligned(domain, header_from, adkim),
            )
        )
    for item in raw.get("spf") or []:
        domain = _domain(item.get("domain")) or ""
        results.append(
            NormalizedAuthResult(
                method=AuthMethod.SPF,
                domain=domain,
                result=_required_enum_alias(item.get("result"), "spf result"),
                scope=_enum(SpfScope, item.get("scope"), "spf scope"),
                human_result=_text(item.get("human_result"), 255),
                aligned=is_aligned(domain, header_from, aspf),
            )
        )
    return tuple(results)


def _required_enum_alias(value: Any, field: str) -> AuthResultValue:
    result = _enum(AuthResultValue, value if value is not None else "", field, _RESULT_ALIASES)
    return result or AuthResultValue.NONE


def _record(
    raw: dict[str, Any], adkim: AlignmentMode | None, aspf: AlignmentMode | None
) -> NormalizedRecord:
    source = raw.get("source") or {}
    try:
        ip = ipaddress.ip_address(str(source.get("ip_address", "")).strip())
    except ValueError:
        raise _invalid(f"invalid source IP {source.get('ip_address')!r}") from None

    try:
        count = int(raw.get("count"))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise _invalid(f"invalid message count {raw.get('count')!r}") from None

    identifiers = raw.get("identifiers") or {}
    header_from = _domain(identifiers.get("header_from"))
    if not header_from:
        raise _invalid("record without header_from")

    evaluated = raw.get("policy_evaluated") or {}
    reasons = tuple(
        {"type": str(r.get("type") or "")[:64], "comment": str(r.get("comment") or "")[:255]}
        for r in (evaluated.get("policy_override_reasons") or [])
        if isinstance(r, dict)
    )
    return NormalizedRecord(
        source_ip=ip,
        message_count=count,
        header_from=header_from,
        envelope_from=_domain(identifiers.get("envelope_from")),
        envelope_to=_domain(identifiers.get("envelope_to")),
        disposition=_required_enum(Disposition, evaluated.get("disposition"), "disposition"),
        eval_dkim=_enum(PolicyEvalResult, evaluated.get("dkim"), "policy_evaluated dkim"),
        eval_spf=_enum(PolicyEvalResult, evaluated.get("spf"), "policy_evaluated spf"),
        override_reasons=reasons,
        auth_results=_auth_results(raw.get("auth_results") or {}, header_from, adkim, aspf),
    )


def normalize(parsed: dict[str, Any], *, begin_epoch: int, end_epoch: int) -> NormalizedReport:
    metadata = parsed.get("report_metadata") or {}
    policy = parsed.get("policy_published") or {}

    reporter_org = _text(metadata.get("org_name"), 255)
    report_id = _text(metadata.get("report_id"), 255)
    policy_domain = _domain(policy.get("domain"))
    if not reporter_org or not report_id or not policy_domain:
        raise _invalid("missing org_name, report_id or policy domain")

    adkim = _enum(AlignmentMode, policy.get("adkim"), "adkim")
    aspf = _enum(AlignmentMode, policy.get("aspf"), "aspf")
    schema = "rfc9990" if parsed.get("xml_namespace") == RFC9990_NAMESPACE else "draft"

    return NormalizedReport(
        reporter_org=reporter_org,
        reporter_email=_text(metadata.get("org_email"), 320),
        external_report_id=report_id,
        date_begin=datetime.fromtimestamp(begin_epoch, tz=UTC),
        date_end=datetime.fromtimestamp(end_epoch, tz=UTC),
        policy_domain=policy_domain,
        policy_p=_required_enum(DmarcPolicy, policy.get("p"), "policy p"),
        policy_sp=_enum(DmarcPolicy, policy.get("sp"), "policy sp"),
        policy_pct=_pct(policy.get("pct")),
        policy_adkim=adkim,
        policy_aspf=aspf,
        policy_fo=_text(policy.get("fo"), 16),
        schema=schema,
        records=tuple(_record(r, adkim, aspf) for r in parsed.get("records") or []),
    )
