"""Application-owned normalized report model (plan §8).

Dashboard queries and storage depend only on these types - never on parsedmarc's
output - so the parsing engine can change without touching the rest of the app.
"""

from dataclasses import dataclass, field
from datetime import datetime
from ipaddress import IPv4Address, IPv6Address

from app.database.models.enums import (
    AlignmentMode,
    AuthMethod,
    AuthResultValue,
    Disposition,
    DmarcPolicy,
    PolicyEvalResult,
    SpfScope,
)


@dataclass(frozen=True)
class NormalizedAuthResult:
    """One raw SPF or DKIM result as reported (<auth_results>)."""

    method: AuthMethod
    domain: str
    result: AuthResultValue
    selector: str | None = None  # DKIM only
    scope: SpfScope | None = None  # SPF only
    human_result: str | None = None
    # Application-derived: does `domain` align with the record's header_from under
    # the published adkim/aspf mode? (Independent of whether the result passed.)
    aligned: bool | None = None


@dataclass(frozen=True)
class NormalizedRecord:
    source_ip: IPv4Address | IPv6Address
    message_count: int
    header_from: str
    disposition: Disposition
    # Reporter-evaluated, DMARC-aligned results from <policy_evaluated> (source data).
    eval_dkim: PolicyEvalResult | None
    eval_spf: PolicyEvalResult | None
    envelope_from: str | None = None
    envelope_to: str | None = None
    override_reasons: tuple[dict[str, str], ...] = ()
    auth_results: tuple[NormalizedAuthResult, ...] = ()

    @property
    def derived_dmarc_pass(self) -> bool:
        """Plan §8.3: DMARC passes when aligned DKIM OR aligned SPF passed.

        <policy_evaluated> dkim/spf are the reporter's *aligned* results (RFC 7489
        Appendix C), so raw <auth_results> passes are deliberately not used here.
        """
        return PolicyEvalResult.PASS in (self.eval_dkim, self.eval_spf)


@dataclass(frozen=True)
class NormalizedReport:
    reporter_org: str
    external_report_id: str
    date_begin: datetime  # timezone-aware UTC
    date_end: datetime
    policy_domain: str
    policy_p: DmarcPolicy
    reporter_email: str | None = None
    policy_sp: DmarcPolicy | None = None
    policy_pct: int | None = None
    policy_adkim: AlignmentMode | None = None
    policy_aspf: AlignmentMode | None = None
    policy_fo: str | None = None
    schema: str = "draft"  # "draft" (RFC 7489) or "rfc9990"
    records: tuple[NormalizedRecord, ...] = field(default=())
