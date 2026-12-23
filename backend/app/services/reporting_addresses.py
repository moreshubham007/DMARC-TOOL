"""The shared reporting address every customer publishes in rua=, changeable by a platform admin.

Until an admin sets one it is REPORTING_LOCAL_PART@REPORTING_DOMAIN from the environment.
A change never strands a customer: every earlier address stays accepted by the collector
and still verifies a domain, so reports keep flowing while customers update their DNS.
The mailbox itself is still IMAP_* in the environment; a new address must deliver to it.
"""

import re
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.database.models import ReportingAddress, User
from app.services import reporting_tokens
from app.services.audit import record_audit
from app.services.domain_names import normalize_domain
from app.services.errors import ValidationError

# Same rule as REPORTING_LOCAL_PART. No "+": it separates the tags old addresses carried.
_LOCAL_PART = re.compile(r"^[a-z0-9][a-z0-9.-]{0,30}$")


def accepted(db: Session, settings: Settings | None = None) -> list[str]:
    """Every address we accept, the current one first, then the most recently replaced."""
    rows = db.scalars(
        select(ReportingAddress.address).order_by(
            ReportingAddress.is_current.desc(), ReportingAddress.updated_at.desc()
        )
    ).all()
    if rows:
        return list(rows)
    settings = settings or get_settings()
    return [
        reporting_tokens.shared_address(
            settings.reporting_local_part, settings.reporting_domain
        ).lower()
    ]


def current(db: Session, settings: Settings | None = None) -> str:
    return accepted(db, settings)[0]


def domain_of(address: str) -> str:
    return address.rpartition("@")[2]


def is_ours(recipient: str, addresses: Iterable[str]) -> bool:
    """True if `recipient` is one of `addresses`, ignoring case, a display name and a +tag."""
    return any(
        reporting_tokens.is_shared_address(recipient, a.rpartition("@")[0], domain_of(a))
        for a in addresses
    )


def normalize(raw: str) -> str:
    local, sep, domain = raw.strip().lower().rpartition("@")
    if not sep or not _LOCAL_PART.match(local):
        raise ValidationError(
            "Enter an address like reports@example.com. Before the @, use only letters, "
            "digits, dots and hyphens."
        )
    return f"{local}@{normalize_domain(domain)}"


def set_current(db: Session, raw: str, *, actor: User, settings: Settings | None = None) -> str:
    """Make `raw` the address customers are told to publish. Earlier ones stay accepted."""
    address = normalize(raw)
    previous = current(db, settings)
    if address == previous:
        return address
    rows = {row.address: row for row in db.scalars(select(ReportingAddress))}
    if not rows:  # the first change: keep accepting the environment's address
        db.add(ReportingAddress(address=previous))
    for row in rows.values():
        row.is_current = False
    db.flush()  # before setting the new one: at most one row may be current
    if address in rows:
        rows[address].is_current = True
    else:
        db.add(ReportingAddress(address=address, is_current=True))
    db.flush()
    record_audit(
        db,
        action="platform.reporting_address_changed",
        organization_id=None,
        actor_user_id=actor.id,
        target_type="reporting_address",
        details={"from": previous, "to": address},
    )
    return address
