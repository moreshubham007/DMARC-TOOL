"""Customer-facing DNS setup instructions.

Safety rules (plan §6.2):
- Never change or downgrade an existing policy (p=, sp=, pct= ... are kept verbatim).
- Keep the customer's existing rua destinations; only add ours.
- If the current record is malformed/duplicated or DNS could not be read, do not
  generate a replacement record (it could silently weaken an intended policy).
"""

from dataclasses import dataclass
from enum import StrEnum

from app.database.models.enums import DnsCheckStatus
from app.services.dns.checks import DnsCheckOutcome
from app.services.dns.dmarc_record import DmarcRecord, render_tags


class Publisher(StrEnum):
    CUSTOMER = "customer"  # customer edits their own DNS zone
    PLATFORM = "platform"  # platform operator publishes in the reporting domain's zone


@dataclass(frozen=True)
class DnsInstruction:
    record_type: str
    name: str
    value: str | None  # None: no safe automatic suggestion; see note
    publisher: Publisher
    note: str


def suggest_dmarc_record(
    record: DmarcRecord | None, reporting_address: str, reporting_domains: tuple[str, ...]
) -> tuple[str, bool]:
    """Return (suggested TXT value, already_configured).

    rua= addresses at any of `reporting_domains` (ours, current and earlier) are replaced.
    """
    mailto = f"mailto:{reporting_address}"
    if record is None:
        return (
            f"v=DMARC1; p=reject; pct=100; rua={mailto}; ri=86400; aspf=s; adkim=s",
            False,
        )
    if reporting_address.lower() in record.rua_addresses():
        return record.raw.strip(), True

    ours = tuple(f"@{d.lower()}" for d in reporting_domains)
    kept = [u.raw for u in record.rua if not u.address.lower().endswith(ours)]
    new_rua = ",".join([*kept, mailto])

    tags = list(record.tags)
    names = [name for name, _ in tags]
    if "rua" in names:
        tags[names.index("rua")] = ("rua", new_rua)
    else:
        insert_at = names.index("p") + 1 if "p" in names else len(tags)
        tags.insert(insert_at, ("rua", new_rua))
    return render_tags(tags), False


def build_dmarc_instruction(
    outcome: DnsCheckOutcome | None, reporting_address: str, reporting_domains: tuple[str, ...]
) -> tuple[DnsInstruction, bool]:
    """Instruction for the customer's _dmarc record, plus whether our address is published."""
    name = outcome.queried_name if outcome else ""
    status = outcome.status if outcome else None

    if status in (DnsCheckStatus.MALFORMED, DnsCheckStatus.MULTIPLE):
        return (
            DnsInstruction(
                "TXT",
                name,
                None,
                Publisher.CUSTOMER,
                "Your current DMARC record is invalid or duplicated. Fix it so exactly one "
                f"valid record remains, and add mailto:{reporting_address} to its rua= tag. "
                "Keep your intended policy (p=).",
            ),
            False,
        )
    if status is None:
        return (
            DnsInstruction("TXT", name, None, Publisher.CUSTOMER, "DNS has not been checked yet."),
            False,
        )
    if status in (DnsCheckStatus.TIMEOUT, DnsCheckStatus.ERROR):
        return (
            DnsInstruction(
                "TXT",
                name,
                None,
                Publisher.CUSTOMER,
                "We could not read your DNS. Run the check again in a few minutes.",
            ),
            False,
        )

    record = outcome.record if outcome and status == DnsCheckStatus.VALID else None
    value, configured = suggest_dmarc_record(record, reporting_address, reporting_domains)
    ours = tuple(f"@{d.lower()}" for d in reporting_domains)
    if configured:
        note = "Your DMARC record already sends aggregate reports to us. No change needed."
    elif record is None:
        note = (
            "No DMARC record found. Publish this record to start receiving reports. "
            "p=reject with strict alignment (aspf=s, adkim=s) tells receivers to reject "
            "every message that does not pass SPF or DKIM on exactly this domain, so set up "
            "SPF and DKIM for all your senders first, or start with p=none to only monitor."
        )
    elif any(a.endswith(ours) for a in record.rua_addresses()):
        note = (
            "Our reporting address has changed. Replace your DMARC record with this value: "
            "it swaps our old address for the new one and keeps your policy and other report "
            "destinations. Reports sent to the old address are still accepted meanwhile."
        )
    else:
        note = (
            "Replace your current DMARC record with this value. Only rua= changes; your "
            "policy and existing report destinations are kept."
        )
    note += " DNS changes can take up to the record's TTL (often hours) to be visible, and "
    note += "reports usually arrive about 24 hours after that."
    return DnsInstruction("TXT", name, value, Publisher.CUSTOMER, note), configured


def build_tls_rpt_instruction(domain_name: str, reporting_address: str) -> DnsInstruction:
    """_smtp._tls record asking senders for SMTP TLS reports (RFC 8460 section 3).

    Not checked in DNS: it is optional, and reports for it are accepted only for domains
    already verified through their DMARC record (app/ingestion/domain_owner.py).
    """
    return DnsInstruction(
        "TXT",
        f"_smtp._tls.{domain_name}",
        f"v=TLSRPTv1; rua=mailto:{reporting_address}",
        Publisher.CUSTOMER,
        "Optional. Senders such as Google and Microsoft then send a daily report on whether "
        "their mail to you was delivered over an encrypted (TLS) connection, and why it "
        "failed when it was not. If you already have this record, add our address to its "
        "rua= with a comma instead of replacing it.",
    )


def build_authorization_instruction(
    outcome: DnsCheckOutcome | None, authorization_name: str
) -> DnsInstruction:
    if outcome and outcome.status == DnsCheckStatus.VALID:
        note = "Authorization record is published."
    else:
        note = (
            "Receivers only send reports to our domain if this record exists. It is "
            "published by the platform operator in the reporting domain's DNS; "
            "no action is needed from you."
        )
    return DnsInstruction("TXT", authorization_name, "v=DMARC1", Publisher.PLATFORM, note)
