"""Static schema conventions (no database needed). These guard future models too."""

import uuid
from pathlib import Path

from sqlalchemy import DateTime, ForeignKeyConstraint, Uuid

from app.database.models import Base

APP_DIR = Path(__file__).resolve().parents[1] / "app"

# Tables that are not owned by a single tenant.
# Account-level tables (sessions/tokens) belong to a user, not a tenant.
GLOBAL_TABLES = {
    "organizations",
    "users",
    "mailbox_accounts",
    "user_sessions",
    "user_tokens",
    # The operator's billing catalogue: one set of plans and discount codes for the
    # whole platform, managed only by a platform admin. `subscriptions` is NOT here:
    # it is tenant-owned and carries organization_id like every other tenant table.
    "plans",
    "discounts",
    # Updates the platform admin posts to every user, and who acknowledged them.
    "announcements",
    "announcement_acknowledgements",
    # Support chat: kept when the user or organization is deleted (links set NULL).
    "support_tickets",
    "support_messages",
    # The shared reporting address every customer publishes, set by a platform admin.
    "reporting_addresses",
    # Inbox Fairy AI's own key, set by a platform admin.
    "platform_ai_settings",
    # The Google and Microsoft OAuth clients mailboxes sign in with, set by a platform admin.
    "platform_oauth_clients",
    # Names of public sending IPs from reverse DNS: facts about the IP, shared by everyone.
    "sender_names",
}
# Tenant is unknown/optional for some rows (unmatched mail, account-level audit events).
NULLABLE_TENANT_TABLES = {"email_ingestion", "audit_logs"}
# Tables whose rows belong to a tenant and can be referenced by other tenant rows.
TENANT_TABLES = set(Base.metadata.tables) - GLOBAL_TABLES - {"organization_members"}


def test_primary_keys_are_uuid() -> None:
    for table in Base.metadata.sorted_tables:
        pk = list(table.primary_key.columns)
        assert [c.name for c in pk] == ["id"], table.name
        assert isinstance(pk[0].type, Uuid), table.name
        assert pk[0].type.python_type is uuid.UUID, table.name


def test_foreign_key_columns_match_referenced_type() -> None:
    for table in Base.metadata.sorted_tables:
        for fk in table.foreign_keys:
            local, remote = fk.parent, fk.column
            assert type(local.type) is type(remote.type), f"{table.name}.{local.name}"


def test_timestamps_are_timezone_aware() -> None:
    for table in Base.metadata.sorted_tables:
        for col in table.columns:
            if isinstance(col.type, DateTime):
                assert col.type.timezone, f"{table.name}.{col.name} must be timezone-aware"


def test_tenant_tables_have_organization_id() -> None:
    for name in TENANT_TABLES:
        col = Base.metadata.tables[name].columns.get("organization_id")
        assert col is not None, f"{name} is missing organization_id"
        assert col.nullable == (name in NULLABLE_TENANT_TABLES), name


def test_references_between_tenant_tables_include_organization_id() -> None:
    """A tenant row may only point at another tenant row via (organization_id, id)."""
    for table in Base.metadata.sorted_tables:
        for constraint in table.constraints:
            if not isinstance(constraint, ForeignKeyConstraint):
                continue
            target = constraint.referred_table.name
            if table.name in TENANT_TABLES and target in TENANT_TABLES:
                cols = [c.name for c in constraint.columns]
                assert cols[0] == "organization_id" and len(cols) == 2, (
                    f"{table.name} -> {target} must use a composite (organization_id, id) FK"
                )


def test_no_create_all_in_application_code() -> None:
    """Schema changes go through Alembic only (plan §5.3)."""
    offenders = [
        str(p.relative_to(APP_DIR))
        for p in APP_DIR.rglob("*.py")
        if "create_all(" in p.read_text(encoding="utf-8")
    ]
    assert offenders == []
