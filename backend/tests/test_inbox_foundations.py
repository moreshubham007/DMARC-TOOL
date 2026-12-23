"""Master inbox, phase 1: secret encryption, the SSRF guard, permissions, the plan limit
and what happens to mailboxes when members or organizations go."""

import socket
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import crypto
from app.core.config import Settings
from app.database.models import (
    AiSettings,
    AiUsage,
    InboxAccount,
    InboxAccountAccess,
    InboxFolder,
    InboxMessage,
    Organization,
    OrganizationMember,
    User,
)
from app.database.models.enums import InboxFolderRole, InboxProvider, MemberRole
from app.inbox.hosts import IMAP_PORTS, SMTP_PORTS, public_addresses
from app.services import billing_service, platform_admin_service
from app.services.errors import ConflictError, UnavailableError, ValidationError
from app.services.permissions import Permission, has_permission
from tests.helpers import make_settings
from tests.test_schema_constraints import violates

KEY_A = Fernet.generate_key().decode()
KEY_B = Fernet.generate_key().decode()


def keys(*values: str) -> Settings:
    return make_settings(mailbox_encryption_keys=SecretStr(",".join(values)))


# --------------------------------------------------------------------------- encryption


def test_secrets_round_trip_and_are_not_stored_in_plain_text() -> None:
    settings = keys(KEY_A)
    token = crypto.encrypt("app-password-123", settings)
    assert b"app-password-123" not in token
    assert crypto.decrypt(token, settings) == "app-password-123"


def test_keys_rotate_without_losing_secrets() -> None:
    old = crypto.encrypt("pw", keys(KEY_A))
    both = keys(KEY_B, KEY_A)  # the new key first; the old one still decrypts
    assert crypto.decrypt(old, both) == "pw"
    rotated = crypto.rotate(old, both)
    assert crypto.decrypt(rotated, keys(KEY_B)) == "pw"  # the old key can now be dropped
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt(old, keys(KEY_B))


def test_without_a_key_mailboxes_cannot_be_connected() -> None:
    with pytest.raises(UnavailableError, match="MAILBOX_ENCRYPTION_KEYS"):
        crypto.encrypt("pw", make_settings(mailbox_encryption_keys=SecretStr("")))


# --------------------------------------------------------------------------- SSRF guard


def resolving_to(*addresses: str) -> Callable[[str, int], list[str]]:
    return lambda host, port: list(addresses)


def test_a_public_mail_server_is_allowed() -> None:
    name, addresses = public_addresses(
        "IMAP.Example.com.", 993, IMAP_PORTS, resolve=resolving_to("93.184.216.34", "2606:4700::1")
    )
    assert name == "imap.example.com"
    assert addresses == ["93.184.216.34", "2606:4700::1"]


@pytest.mark.parametrize(
    "address",
    [
        "10.0.0.2",  # our own private network
        "127.0.0.1",
        "169.254.169.254",  # cloud metadata service
        "172.17.0.1",  # Docker bridge
        "192.168.1.5",
        "100.64.0.1",  # carrier-grade NAT
        "0.0.0.0",  # noqa: S104 - a resolved address we must refuse, not a bind
        "224.0.0.1",
        "::1",
        "fc00::1",
        "fe80::1%eth0",
        "::ffff:127.0.0.1",  # IPv4-mapped loopback
    ],
)
def test_private_and_reserved_addresses_are_refused(address: str) -> None:
    with pytest.raises(ValidationError, match="private or reserved"):
        public_addresses("imap.example.com", 993, IMAP_PORTS, resolve=resolving_to(address))


def test_one_private_address_among_public_ones_is_refused() -> None:
    with pytest.raises(ValidationError, match="private or reserved"):
        public_addresses(
            "imap.example.com", 993, IMAP_PORTS, resolve=resolving_to("93.184.216.34", "10.0.0.2")
        )


@pytest.mark.parametrize(
    ("host", "port", "ports", "message"),
    [
        ("imap.example.com", 143, IMAP_PORTS, "port 993"),  # plain-text IMAP
        ("smtp.example.com", 25, SMTP_PORTS, "port 465 or 587"),
        ("10.0.0.2", 993, IMAP_PORTS, "server's name"),
        ("https://imap.example.com", 993, IMAP_PORTS, "server's name"),
        ("localhost", 993, IMAP_PORTS, "server's name"),
        ("postgres", 993, IMAP_PORTS, "server's name"),  # a Compose service name
    ],
)
def test_bad_servers_and_ports_are_refused(
    host: str, port: int, ports: frozenset[int], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        public_addresses(host, port, ports, resolve=resolving_to("93.184.216.34"))


def test_a_server_that_does_not_resolve_is_refused() -> None:
    def fail(host: str, port: int) -> list[str]:
        raise socket.gaierror("Name or service not known")

    with pytest.raises(ValidationError, match="could not be found"):
        public_addresses("imap.example.com", 993, IMAP_PORTS, resolve=fail)


# --------------------------------------------------------------------------- permissions


def test_who_may_connect_reply_and_manage() -> None:
    assert not has_permission(MemberRole.VIEWER, Permission.INBOX_CONNECT)
    assert not has_permission(MemberRole.VIEWER, Permission.INBOX_REPLY)
    assert has_permission(MemberRole.ANALYST, Permission.INBOX_CONNECT)
    assert has_permission(MemberRole.ANALYST, Permission.INBOX_REPLY)
    assert not has_permission(MemberRole.ANALYST, Permission.INBOX_MANAGE)
    assert has_permission(MemberRole.ADMIN, Permission.INBOX_MANAGE)
    assert has_permission(MemberRole.OWNER, Permission.INBOX_MANAGE)
    assert not has_permission(MemberRole.ANALYST, Permission.AI_MANAGE)
    assert has_permission(MemberRole.ADMIN, Permission.AI_MANAGE)
    assert has_permission(MemberRole.OWNER, Permission.AI_MANAGE)


# --------------------------------------------------------------------------- database


def _org(db: Session, slug: str, *, trial_over: bool = False) -> Organization:
    org = Organization(name=slug.title(), slug=slug)
    db.add(org)
    db.flush()
    if trial_over:
        org.trial_ends_at = datetime.now(UTC) - timedelta(days=1)
        db.flush()
    return org


def _member(db: Session, org: Organization, email: str, role: MemberRole) -> User:
    user = User(email=email, password_hash="x")
    db.add(user)
    db.flush()
    db.add(OrganizationMember(organization_id=org.id, user_id=user.id, role=role))
    db.flush()
    return user


def _mailbox(db: Session, org: Organization, email: str = "sales@example.com") -> InboxAccount:
    account = InboxAccount(
        organization_id=org.id,
        provider=InboxProvider.IMAP,
        email_address=email,
        imap_host="imap.example.com",
        username=email,
        credentials_encrypted=b"encrypted",
    )
    db.add(account)
    db.flush()
    return account


def _folder(db: Session, account: InboxAccount) -> InboxFolder:
    folder = InboxFolder(
        organization_id=account.organization_id,
        account_id=account.id,
        name="INBOX",
        display_name="Inbox",
        role=InboxFolderRole.INBOX,
    )
    db.add(folder)
    db.flush()
    return folder


def _message(db: Session, folder: InboxFolder, org: Organization | None = None) -> InboxMessage:
    message = InboxMessage(
        organization_id=org.id if org else folder.organization_id,
        account_id=folder.account_id,
        folder_id=folder.id,
        uid=1,
        subject="Re: pricing",
        from_address="lead@customer.example",
        body_text="Sounds good, let's talk on Monday.",
        received_at=datetime.now(UTC),
        size=1200,
    )
    db.add(message)
    db.flush()
    return message


def test_the_free_tier_allows_one_mailbox(db: Session) -> None:
    org = _org(db, "inbox-free", trial_over=True)
    billing_service.enforce_mailbox_limit(db, org.id)  # 0 of 1
    _mailbox(db, org)
    with pytest.raises(ConflictError, match=r"1 mailbox\(es\)"):
        billing_service.enforce_mailbox_limit(db, org.id)


def test_the_trial_has_no_mailbox_limit(db: Session) -> None:
    org = _org(db, "inbox-trial")
    for n in range(3):
        _mailbox(db, org, f"box{n}@example.com")
    billing_service.enforce_mailbox_limit(db, org.id)


def test_messages_are_searchable(db: Session) -> None:
    org = _org(db, "inbox-search")
    _message(db, _folder(db, _mailbox(db, org)))
    hits = db.scalar(
        select(func.count())
        .select_from(InboxMessage)
        .where(
            InboxMessage.organization_id == org.id,
            InboxMessage.search.op("@@")(func.plainto_tsquery("simple", "monday")),
        )
    )
    assert hits == 1


def test_a_message_cannot_belong_to_another_organizations_folder(db: Session) -> None:
    folder = _folder(db, _mailbox(db, _org(db, "inbox-victim")))
    with violates(db, "fk_inbox_messages_organization_id"):
        _message(db, folder, org=_org(db, "inbox-attacker"))


def test_removing_a_member_removes_their_mailbox_access(db: Session) -> None:
    org = _org(db, "inbox-access")
    user = _member(db, org, "rep@inbox-access.example", MemberRole.ANALYST)
    account = _mailbox(db, org)
    db.add(InboxAccountAccess(organization_id=org.id, account_id=account.id, user_id=user.id))
    db.flush()

    member = db.scalars(select(OrganizationMember).where(OrganizationMember.user_id == user.id))
    db.delete(member.one())
    db.flush()
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(InboxAccountAccess)) == 0


def test_deleting_an_organization_deletes_its_mailboxes_and_their_mail(db: Session) -> None:
    org = _org(db, "inbox-gone")
    rep = _member(db, org, "rep@inbox-gone.example", MemberRole.ANALYST)
    account = _mailbox(db, org)
    db.add(InboxAccountAccess(organization_id=org.id, account_id=account.id, user_id=rep.id))
    _message(db, _folder(db, account))
    db.add(AiSettings(organization_id=org.id, enabled=True))
    db.add(AiUsage(organization_id=org.id, month=datetime.now(UTC).date().replace(day=1)))
    operator = User(email="operator@platform.example", password_hash="x", is_platform_admin=True)
    db.add(operator)
    db.flush()

    platform_admin_service.delete_organization(db, org.id, operator)
    db.expire_all()
    for model in (InboxAccount, InboxAccountAccess, InboxFolder, InboxMessage, AiSettings, AiUsage):
        assert db.scalar(select(func.count()).select_from(model)) == 0, model.__name__
