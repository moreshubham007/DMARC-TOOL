import uuid
from datetime import datetime
from ipaddress import IPv4Address, IPv6Address
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    SmallInteger,
    String,
    UniqueConstraint,
    false,
)
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.models.base import (
    Base,
    CreatedAtMixin,
    TenantMixin,
    UUIDPrimaryKeyMixin,
    str_enum,
)
from app.database.models.enums import (
    AlignmentMode,
    AuthMethod,
    AuthResultValue,
    Disposition,
    DmarcPolicy,
    PolicyEvalResult,
    SpfScope,
)


class DmarcReport(UUIDPrimaryKeyMixin, CreatedAtMixin, TenantMixin, Base):
    """Aggregate report metadata. One attachment may contain several reports."""

    __tablename__ = "dmarc_reports"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "domain_id"],
            ["domains.organization_id", "domains.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "attachment_id"],
            ["attachments.organization_id", "attachments.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("organization_id", "id"),
        # Report identity (plan §5.4). Enforced in the DB so concurrent workers cannot
        # insert the same report twice, even when it arrives in a different email.
        UniqueConstraint(
            "organization_id",
            "domain_id",
            "reporter_org",
            "external_report_id",
            "date_begin",
            "date_end",
            name="uq_dmarc_reports_identity",
        ),
        Index(
            "ix_dmarc_reports_organization_id_domain_id_date_begin",
            "organization_id",
            "domain_id",
            "date_begin",
        ),
        # All-domains dashboards filter by organization and date only.
        Index("ix_dmarc_reports_organization_id_date_begin", "organization_id", "date_begin"),
        Index("ix_dmarc_reports_attachment_id", "attachment_id"),
        CheckConstraint("date_end >= date_begin", name="date_range"),
        CheckConstraint("policy_pct IS NULL OR policy_pct BETWEEN 0 AND 100", name="pct_range"),
    )

    domain_id: Mapped[uuid.UUID]
    attachment_id: Mapped[uuid.UUID]
    external_report_id: Mapped[str] = mapped_column(String(255))  # <report_metadata><report_id>
    reporter_org: Mapped[str] = mapped_column(String(255))
    reporter_email: Mapped[str | None] = mapped_column(String(320))
    date_begin: Mapped[datetime]
    date_end: Mapped[datetime]
    # <policy_published>
    policy_domain: Mapped[str] = mapped_column(String(253))
    policy_p: Mapped[DmarcPolicy] = mapped_column(str_enum(DmarcPolicy, "policy_p"))
    policy_sp: Mapped[DmarcPolicy | None] = mapped_column(str_enum(DmarcPolicy, "policy_sp"))
    policy_pct: Mapped[int | None] = mapped_column(SmallInteger)
    policy_adkim: Mapped[AlignmentMode | None] = mapped_column(
        str_enum(AlignmentMode, "policy_adkim")
    )
    policy_aspf: Mapped[AlignmentMode | None] = mapped_column(
        str_enum(AlignmentMode, "policy_aspf")
    )
    policy_fo: Mapped[str | None] = mapped_column(String(16))


class DmarcRecord(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """One <record>: a group of messages from one source IP with identical results."""

    __tablename__ = "dmarc_records"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "report_id"],
            ["dmarc_reports.organization_id", "dmarc_reports.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("organization_id", "id"),
        Index("ix_dmarc_records_report_id", "report_id"),
        Index("ix_dmarc_records_organization_id_source_ip", "organization_id", "source_ip"),
        CheckConstraint("message_count >= 0", name="message_count_non_negative"),
    )

    report_id: Mapped[uuid.UUID]  # FK to dmarc_reports.id (internal), not the external ID
    source_ip: Mapped[IPv4Address | IPv6Address] = mapped_column(INET)
    message_count: Mapped[int]
    header_from: Mapped[str] = mapped_column(String(253))
    envelope_from: Mapped[str | None] = mapped_column(String(253))
    envelope_to: Mapped[str | None] = mapped_column(String(253))
    # --- Reporter-supplied <policy_evaluated> (source data) ---
    disposition: Mapped[Disposition] = mapped_column(str_enum(Disposition, "disposition"))
    eval_dkim: Mapped[PolicyEvalResult | None] = mapped_column(
        str_enum(PolicyEvalResult, "eval_dkim")
    )
    eval_spf: Mapped[PolicyEvalResult | None] = mapped_column(
        str_enum(PolicyEvalResult, "eval_spf")
    )
    # <reason> entries: list of {"type": ..., "comment": ...}; variable shape across reporters.
    override_reasons: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    # --- Application-derived (plan §8.3) ---
    # True when aligned SPF or aligned DKIM passed. Never computed from raw pass counts.
    derived_dmarc_pass: Mapped[bool]
    # Any raw (unaligned) DKIM / SPF pass among the record's auth_results, copied at parse
    # time: the analytics read these instead of probing auth_results for every record, which
    # made the dashboard ~10x slower (Phase 8 load test). Records never change after insert.
    dkim_raw_pass: Mapped[bool] = mapped_column(default=False, server_default=false())
    spf_raw_pass: Mapped[bool] = mapped_column(default=False, server_default=false())


class AuthResult(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """One raw SPF or DKIM result from <auth_results>. A record may have several of each."""

    __tablename__ = "auth_results"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "record_id"],
            ["dmarc_records.organization_id", "dmarc_records.id"],
            ondelete="RESTRICT",
        ),
        Index("ix_auth_results_record_id", "record_id"),
        CheckConstraint("method = 'dkim' OR selector IS NULL", name="selector_dkim_only"),
        CheckConstraint("method = 'spf' OR scope IS NULL", name="scope_spf_only"),
    )

    record_id: Mapped[uuid.UUID]
    method: Mapped[AuthMethod] = mapped_column(str_enum(AuthMethod, "method"))
    domain: Mapped[str] = mapped_column(String(253))
    result: Mapped[AuthResultValue] = mapped_column(str_enum(AuthResultValue, "result"))
    selector: Mapped[str | None] = mapped_column(String(255))  # DKIM only
    scope: Mapped[SpfScope | None] = mapped_column(str_enum(SpfScope, "scope"))  # SPF only
    human_result: Mapped[str | None] = mapped_column(String(255))
    # Application-derived: does `domain` align with the record's header_from?
    aligned: Mapped[bool | None]


class TlsReport(UUIDPrimaryKeyMixin, CreatedAtMixin, TenantMixin, Base):
    """SMTP TLS report (TLS-RPT, RFC 8460): how a sender's TLS connections to the
    domain's mail servers went over one period. Session counts are summed over the
    report's policies for querying; `policies` keeps each policy with its failure details
    as parsed (policy_type, policy_domain, mx_host_patterns, successful/failed_session_count,
    failure_details: [{result_type, failed_session_count, receiving_mx_hostname, ...}])."""

    __tablename__ = "tls_reports"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "domain_id"],
            ["domains.organization_id", "domains.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "attachment_id"],
            ["attachments.organization_id", "attachments.id"],
            ondelete="RESTRICT",
        ),
        # report-id is unique per reporting organization (RFC 8460 section 4.4).
        UniqueConstraint(
            "organization_id",
            "domain_id",
            "reporter_org",
            "external_report_id",
            name="uq_tls_reports_identity",
        ),
        Index(
            "ix_tls_reports_organization_id_domain_id_date_begin",
            "organization_id",
            "domain_id",
            "date_begin",
        ),
        Index("ix_tls_reports_organization_id_date_begin", "organization_id", "date_begin"),
        Index("ix_tls_reports_attachment_id", "attachment_id"),
        CheckConstraint("date_end >= date_begin", name="date_range"),
        CheckConstraint(
            "successful_sessions >= 0 AND failed_sessions >= 0", name="sessions_non_negative"
        ),
    )

    domain_id: Mapped[uuid.UUID]
    attachment_id: Mapped[uuid.UUID]
    external_report_id: Mapped[str] = mapped_column(String(255))  # "report-id"
    reporter_org: Mapped[str] = mapped_column(String(255))  # "organization-name"
    contact_info: Mapped[str | None] = mapped_column(String(512))
    date_begin: Mapped[datetime]
    date_end: Mapped[datetime]
    successful_sessions: Mapped[int] = mapped_column(BigInteger)
    failed_sessions: Mapped[int] = mapped_column(BigInteger)
    policies: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
