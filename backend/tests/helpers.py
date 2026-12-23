"""Test doubles and sample data shared by Phase 3/4 tests. All data is synthetic."""

import gzip
import io
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import format_datetime
from typing import TYPE_CHECKING

from app.core.config import Settings, get_settings
from app.ingestion.source import MessageRef

if TYPE_CHECKING:
    from sqlalchemy.orm import Session
from app.services.dns.resolver import LookupStatus, TxtLookup

REPORT_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<feedback>
  <report_metadata>
    <org_name>reporter.example</org_name>
    <email>dmarc-reports@reporter.example</email>
    <report_id>test-report-1</report_id>
    <date_range><begin>1767225600</begin><end>1767311999</end></date_range>
  </report_metadata>
  <policy_published><domain>a.example</domain><p>none</p></policy_published>
  <record>
    <row>
      <source_ip>192.0.2.1</source_ip><count>2</count>
      <policy_evaluated><disposition>none</disposition><dkim>pass</dkim><spf>fail</spf></policy_evaluated>
    </row>
    <identifiers><header_from>a.example</header_from></identifiers>
    <auth_results><dkim><domain>a.example</domain><result>pass</result></dkim></auth_results>
  </record>
</feedback>
"""


def make_settings(**overrides: object) -> Settings:
    base = {
        "reporting_domain": "reports.test.example",
        "reporting_local_part": "reports",
        "imap_recipient_header": "Delivered-To",
        "max_ingestion_attempts": 3,
    }
    base.update(overrides)
    return get_settings().model_copy(update=base)


def zip_bytes(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def gzip_bytes(content: bytes) -> bytes:
    return gzip.compress(content)


def build_email(
    *,
    delivered_to: list[str] | None = None,
    to: str = "someone@customer.example",
    attachments: list[tuple[str, str, bytes]] | None = None,
    message_id: str | None = None,
) -> bytes:
    """Build a report email. `delivered_to` headers are PREPENDED (top-most first),
    as a receiving MTA would add them."""
    msg = EmailMessage()
    msg["From"] = "dmarc-reports@reporter.example"
    msg["To"] = to
    msg["Subject"] = "Report Domain: a.example"
    msg["Message-ID"] = message_id or f"<{uuid.uuid4()}@reporter.example>"
    msg["Date"] = format_datetime(datetime(2026, 1, 2, tzinfo=UTC))
    msg.set_content("This is a DMARC aggregate report.")
    for filename, content_type, data in attachments or [
        ("report.xml.gz", "application/gzip", gzip_bytes(REPORT_XML))
    ]:
        maintype, subtype = content_type.split("/")
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=filename)
    raw = msg.as_bytes()
    prefix = b"".join(f"Delivered-To: {addr}\r\n".encode() for addr in delivered_to or [])
    return prefix + raw


@dataclass
class FakeResolver:
    answers: dict[str, TxtLookup] = field(default_factory=dict)
    queried: list[str] = field(default_factory=list)
    ptr: dict[str, str] = field(default_factory=dict)  # ip -> hostname
    addresses: dict[str, set[str]] = field(default_factory=dict)  # hostname -> ips

    def set(self, name: str, *records: str) -> None:
        self.answers[name] = TxtLookup(LookupStatus.FOUND, tuple(records))

    def lookup_txt(self, name: str) -> TxtLookup:
        self.queried.append(name)
        return self.answers.get(name, TxtLookup(LookupStatus.NOT_FOUND))

    def lookup_ptr(self, ip: str) -> str | None:
        return self.ptr.get(ip)

    def lookup_addresses(self, hostname: str) -> "set[str]":  # quoted: `set` above shadows it
        return self.addresses.get(hostname, set())


def verify_domain(
    db: "Session",
    *,
    organization_id: uuid.UUID,
    domain_id: uuid.UUID,
    domain_name: str,
    reporting_address: str,
    settings: Settings,
    policy: str = "p=none",
) -> None:
    """Publish our address in the domain's DMARC record and run the real DNS check.

    Reports are only accepted for domains with DNS-verified ownership, so a test
    that delivers mail must take a domain through this first.
    """
    from app.services import domain_service

    resolver = FakeResolver()
    resolver.set(f"_dmarc.{domain_name}", f"v=DMARC1; {policy}; rua=mailto:{reporting_address}")
    resolver.set(f"{domain_name}._report._dmarc.{settings.reporting_domain}", "v=DMARC1")
    summary = domain_service.run_dns_check(
        db,
        organization_id=organization_id,
        domain_id=domain_id,
        resolver=resolver,
        settings=settings,
    )
    assert summary.verified, "test domain did not reach DNS-verified ownership"


@dataclass
class FakeMailSource:
    messages: dict[int, bytes] = field(default_factory=dict)
    uidvalidity: int = 7
    folder: str = "INBOX"
    processed: set[int] = field(default_factory=set)
    fetched: list[int] = field(default_factory=list)
    fail_mark: bool = False
    fail_fetch_with: BaseException | None = None
    opened: int = 0
    closed: int = 0

    def add(self, uid: int, raw: bytes) -> None:
        self.messages[uid] = raw

    def open(self) -> int:
        self.opened += 1
        return self.uidvalidity

    def list_pending(self, limit: int) -> list[MessageRef]:
        uids = sorted(u for u in self.messages if u not in self.processed)[:limit]
        return [MessageRef(u, len(self.messages[u])) for u in uids]

    def fetch(self, uid: int) -> bytes:
        if self.fail_fetch_with is not None:
            raise self.fail_fetch_with
        self.fetched.append(uid)
        return self.messages[uid]

    def mark_processed(self, uid: int) -> None:
        if self.fail_mark:
            raise OSError("connection lost")
        self.processed.add(uid)

    def close(self) -> None:
        self.closed += 1


@dataclass
class FakeDispatcher:
    sent: list[uuid.UUID] = field(default_factory=list)
    fail: bool = False

    def dispatch(self, job_id: uuid.UUID) -> None:
        if self.fail:
            raise ConnectionError("broker unavailable")
        self.sent.append(job_id)
