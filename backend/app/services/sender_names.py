"""Name the senders behind source IPs ("Twilio SendGrid", "Google", ...).

An IP's reverse-DNS hostname is trusted only when that hostname resolves back to the
same IP (forward-confirmed), because whoever controls an IP can set its PTR to anything,
including mail.google.com. The hostname's base domain is then looked up in parsedmarc's
bundled map of ~38,000 sending services; unknown ones are named by their base domain.
"""

import csv
import ipaddress
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path

import parsedmarc
from parsedmarc.utils import get_base_domain
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.database.models import SenderName
from app.services.dns.resolver import HostResolver

REFRESH_AFTER = timedelta(days=30)  # providers move IPs; names are looked up again
BATCH_SIZE = 25  # each IP can take ~6 s of DNS when servers do not answer; runs every minute

_MAP_FILE = Path(parsedmarc.__file__).parent / "resources" / "maps" / "base_reverse_dns_map.csv"


@cache
def _services() -> dict[str, tuple[str, str | None]]:
    # Read here rather than with parsedmarc's loader: it opens the file without an
    # encoding, which fails on non-UTF-8 platform defaults.
    with _MAP_FILE.open(encoding="utf-8", newline="") as f:
        rows = csv.DictReader(f)
        return {
            r["base_reverse_dns"].strip().lower(): (r["name"].strip(), r["type"].strip() or None)
            for r in rows
        }


def identify(resolver: HostResolver, ip: str) -> tuple[str | None, str | None, str | None]:
    """(hostname, name, category) for `ip`, or all None when it cannot be confirmed."""
    hostname = resolver.lookup_ptr(ip)
    if not hostname:
        return None, None, None
    target = ipaddress.ip_address(ip)
    confirmed = any(_same_ip(a, target) for a in resolver.lookup_addresses(hostname))
    if not confirmed:
        return None, None, None
    base = (get_base_domain(hostname) or hostname).lower()
    name, category = _services().get(base, (base, None))
    return hostname[:253], name[:255], category[:64] if category else None


def _same_ip(text: str, target: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    try:
        return ipaddress.ip_address(text) == target
    except ValueError:
        return False


def name_pending(
    db: Session, resolver: HostResolver, *, limit: int = BATCH_SIZE, now: datetime | None = None
) -> int:
    """Name up to `limit` IPs that are new or due a refresh. Returns how many were done.

    Rows are locked with SKIP LOCKED, so overlapping runs never look up the same IP.
    """
    now = now or datetime.now(UTC)
    rows = db.scalars(
        select(SenderName)
        .where(
            or_(SenderName.looked_up_at.is_(None), SenderName.looked_up_at < now - REFRESH_AFTER)
        )
        .order_by(SenderName.looked_up_at.asc().nulls_first())
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).all()
    for row in rows:
        row.hostname, row.name, row.category = identify(resolver, str(row.ip))
        row.looked_up_at = now
    db.flush()
    return len(rows)
