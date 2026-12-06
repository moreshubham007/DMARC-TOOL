"""Resolve a report's domain to its DNS-verified owning organization.

Replaces per-domain recipient tokens: every customer sends reports to the one
shared address, so the tenant is taken from the report itself. The domain in the
report is sender-controlled, so it is only trusted through DomainStatus.ACTIVE,
which domain_service sets only once our reporting address is published in that
domain's own _dmarc TXT record. Publishing that requires control of the domain's
DNS, so ACTIVE is proof of ownership.

A domain is unique per organization, not globally, so two organizations can both
add it. Only one can normally be ACTIVE (only one can publish our address), but
if several are, there is nothing left to break the tie and the report is dropped
rather than attributed to a guess.

What this does NOT prevent: ownership is checked per domain, not per sender, so
anyone who knows the shared address and a verified customer domain can post a
report that is attributed to that customer. The per-domain token used to make the
address itself the secret. Still prevented: attribution to a domain nobody has
verified, and any cross-tenant leak. Close the gap by verifying the sending
reporter (DMARC/DKIM on the report email) if this becomes a concern.

Subdomains: a report's policy domain may be a subdomain of the registered one
(validator.domain_covers allows it), so an exact match is tried first and then
each parent label, longest first. The organization owning the most specific
verified domain wins.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models import Domain, ReportingEndpoint
from app.database.models.enums import DomainStatus, EndpointStatus

MAX_LABELS = 10  # a report domain deeper than this is not worth walking


@dataclass(frozen=True)
class DomainOwner:
    organization_id: uuid.UUID
    domain_id: uuid.UUID
    domain_name: str
    # email_ingestion.tenant_matches_endpoint requires the tenant and the endpoint to
    # be set together, so a domain without an active endpoint cannot receive mail.
    endpoint_id: uuid.UUID


def candidate_names(policy_domain: str) -> list[str]:
    """The domain and its parents, most specific first, never the bare TLD.

    mail.acme.example -> ["mail.acme.example", "acme.example"]
    """
    labels = policy_domain.strip().strip(".").lower().split(".")
    if len(labels) > MAX_LABELS:
        labels = labels[-MAX_LABELS:]
    return [".".join(labels[i:]) for i in range(len(labels) - 1)] or labels


def resolve_owner(db: Session, policy_domain: str) -> DomainOwner | None:
    """The organization that has DNS-verified ownership of `policy_domain`.

    None when no verified organization claims it, or when more than one does.
    """
    if not policy_domain:
        return None
    for name in candidate_names(policy_domain):
        rows = db.execute(
            select(
                Domain.organization_id,
                Domain.id,
                Domain.domain_name,
                ReportingEndpoint.id,
            )
            .join(
                ReportingEndpoint,
                (ReportingEndpoint.organization_id == Domain.organization_id)
                & (ReportingEndpoint.domain_id == Domain.id)
                & (ReportingEndpoint.status == EndpointStatus.ACTIVE),
            )
            .where(Domain.domain_name == name, Domain.status == DomainStatus.ACTIVE)
            .limit(2)  # one extra row is all we need to detect ambiguity
        ).all()
        if len(rows) > 1:
            return None  # two verified claimants: no tie-break without a token
        if rows:
            return DomainOwner(*rows[0])
    return None
