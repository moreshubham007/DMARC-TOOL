"""Role-based permissions (plan §4.2). Enforced by backend dependencies, never only in the UI."""

from enum import StrEnum

from app.database.models.enums import MemberRole


class Permission(StrEnum):
    ORGANIZATION_VIEW = "organization:view"
    ORGANIZATION_UPDATE = "organization:update"
    MEMBERS_VIEW = "members:view"
    MEMBERS_MANAGE = "members:manage"
    DOMAINS_VIEW = "domains:view"
    DOMAINS_MANAGE = "domains:manage"
    DNS_CHECK_RUN = "dns:check"
    REPORTS_VIEW = "reports:view"
    # Master inbox. Reading a mailbox also needs a grant for that mailbox
    # (inbox_account_access); these only say who may connect, reply and manage access.
    INBOX_CONNECT = "inbox:connect"
    INBOX_REPLY = "inbox:reply"
    INBOX_MANAGE = "inbox:manage"  # any mailbox's access, and remove any mailbox
    AI_MANAGE = "ai:manage"  # turn AI features on or off, and set the AI key
    AI_USE = "ai:use"  # ask for AI explanations and answers: each uses the AI allowance
    # Owner-only: granted only via MemberRole.OWNER's frozenset(Permission) below,
    # never added to _VIEW or the admin set.
    AUDIT_LOG_VIEW = "audit_log:view"
    OWNERSHIP_TRANSFER = "organization:transfer_ownership"
    DOMAINS_DELETE = "domains:delete"  # permanent: destroys report history
    BILLING_MANAGE = "billing:manage"  # choose, pay for and switch the plan


_VIEW = {
    Permission.ORGANIZATION_VIEW,
    Permission.MEMBERS_VIEW,
    Permission.DOMAINS_VIEW,
    Permission.REPORTS_VIEW,
}

_ANALYST = {
    Permission.DNS_CHECK_RUN,
    Permission.INBOX_CONNECT,
    Permission.INBOX_REPLY,
    Permission.AI_USE,
}

ROLE_PERMISSIONS: dict[MemberRole, frozenset[Permission]] = {
    MemberRole.VIEWER: frozenset(_VIEW),
    MemberRole.ANALYST: frozenset(_VIEW | _ANALYST),
    MemberRole.ADMIN: frozenset(
        _VIEW
        | _ANALYST
        | {
            Permission.DOMAINS_MANAGE,
            Permission.MEMBERS_MANAGE,
            Permission.INBOX_MANAGE,
            Permission.AI_MANAGE,
        }
    ),
    MemberRole.OWNER: frozenset(Permission),
}

ROLE_RANK = {MemberRole.VIEWER: 0, MemberRole.ANALYST: 1, MemberRole.ADMIN: 2, MemberRole.OWNER: 3}


def has_permission(role: MemberRole, permission: Permission) -> bool:
    return permission in ROLE_PERMISSIONS[role]


def can_manage_role(actor: MemberRole, target: MemberRole) -> bool:
    """Owners manage everyone; admins manage admin/analyst/viewer, never owners."""
    if actor == MemberRole.OWNER:
        return True
    return actor == MemberRole.ADMIN and target != MemberRole.OWNER
