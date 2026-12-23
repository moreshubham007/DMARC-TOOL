import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.models.base import (
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    str_enum,
)
from app.database.models.enums import (
    DmarcPolicy,
    DnsCheckStatus,
    DnsCheckType,
    DomainStatus,
    EndpointStatus,
)


def _tenant_domain_fk() -> ForeignKeyConstraint:
    """(organization_id, domain_id) -> domains: child and domain must share a tenant."""
    return ForeignKeyConstraint(
        ["organization_id", "domain_id"],
        ["domains.organization_id", "domains.id"],
        ondelete="RESTRICT",
    )


class Domain(UUIDPrimaryKeyMixin, TimestampMixin, TenantMixin, Base):
    __tablename__ = "domains"
    __table_args__ = (
        UniqueConstraint("organization_id", "domain_name"),
        UniqueConstraint("organization_id", "id"),  # target for tenant-safe composite FKs
        # Stored in lowercase IDNA (A-label) form; normalization happens in the service layer.
        CheckConstraint("domain_name = lower(domain_name)", name="domain_name_lowercase"),
        CheckConstraint("pct IS NULL OR pct BETWEEN 0 AND 100", name="pct_range"),
    )

    domain_name: Mapped[str] = mapped_column(String(253))
    status: Mapped[DomainStatus] = mapped_column(
        str_enum(DomainStatus, "status"),
        default=DomainStatus.PENDING,
        server_default=DomainStatus.PENDING.value,
    )
    # Last observed published DMARC values (informational; never written back to DNS).
    dmarc_policy: Mapped[DmarcPolicy | None] = mapped_column(str_enum(DmarcPolicy, "dmarc_policy"))
    subdomain_policy: Mapped[DmarcPolicy | None] = mapped_column(
        str_enum(DmarcPolicy, "subdomain_policy")
    )
    pct: Mapped[int | None] = mapped_column(SmallInteger)
    dns_checked_at: Mapped[datetime | None]


class ReportingEndpoint(UUIDPrimaryKeyMixin, TimestampMixin, TenantMixin, Base):
    """A domain's reporting endpoint behind the shared inbound address.

    The address is the same for every customer; this row records the endpoint (and
    the hash of the token its pre-shared-address form carried) and is what
    email_ingestion.reporting_endpoint_id points at.
    """

    __tablename__ = "reporting_endpoints"
    __table_args__ = (
        _tenant_domain_fk(),
        UniqueConstraint("organization_id", "id"),
        Index("ix_reporting_endpoints_organization_id_domain_id", "organization_id", "domain_id"),
        # At most one active endpoint per domain; rotated endpoints are kept as revoked.
        Index(
            "uq_reporting_endpoints_one_active_per_domain",
            "domain_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
        CheckConstraint(
            "recipient_token_hash ~ '^[0-9a-f]{64}$'", name="recipient_token_hash_format"
        ),
        CheckConstraint(
            "(status = 'revoked') = (revoked_at IS NOT NULL)", name="revoked_at_matches_status"
        ),
    )

    domain_id: Mapped[uuid.UUID]
    # Hex SHA-256 of the recipient token. The raw token is never persisted.
    recipient_token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    status: Mapped[EndpointStatus] = mapped_column(
        str_enum(EndpointStatus, "status"),
        default=EndpointStatus.ACTIVE,
        server_default=EndpointStatus.ACTIVE.value,
    )
    revoked_at: Mapped[datetime | None]


class ReportingAddress(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """The shared address customers publish in rua=, as set by a platform admin.

    Platform-wide, so no organization_id. The current row is what setup pages show;
    earlier rows stay accepted so domains still publishing them keep working. With no
    rows, REPORTING_LOCAL_PART@REPORTING_DOMAIN applies (app/services/reporting_addresses.py).
    """

    __tablename__ = "reporting_addresses"
    __table_args__ = (
        Index(
            "uq_reporting_addresses_one_current",
            "is_current",
            unique=True,
            postgresql_where=text("is_current"),
        ),
        CheckConstraint("address = lower(address)", name="address_lowercase"),
    )

    address: Mapped[str] = mapped_column(String(320), unique=True)
    is_current: Mapped[bool] = mapped_column(default=False, server_default=text("false"))


class DnsCheck(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """Append-only DNS lookup history for a domain."""

    __tablename__ = "dns_checks"
    __table_args__ = (
        _tenant_domain_fk(),
        Index(
            "ix_dns_checks_organization_id_domain_id_checked_at",
            "organization_id",
            "domain_id",
            "checked_at",
        ),
    )

    domain_id: Mapped[uuid.UUID]
    check_type: Mapped[DnsCheckType] = mapped_column(str_enum(DnsCheckType, "check_type"))
    record_type: Mapped[str] = mapped_column(String(10), default="TXT", server_default="TXT")
    queried_name: Mapped[str] = mapped_column(String(253))
    value: Mapped[str | None] = mapped_column(Text)
    status: Mapped[DnsCheckStatus] = mapped_column(str_enum(DnsCheckStatus, "status"))
    detail: Mapped[str | None] = mapped_column(Text)
    # SPF/DKIM problems found: [{"level": "error" | "warning", "message": ...}].
    findings: Mapped[list[dict[str, str]] | None] = mapped_column(JSONB)
    checked_at: Mapped[datetime] = mapped_column(server_default=func.now())
