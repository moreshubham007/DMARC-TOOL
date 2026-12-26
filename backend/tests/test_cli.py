"""app/cli.py: the only way to grant/revoke platform admin access. No HTTP endpoint
exists for this on purpose, so it's exercised by calling the CLI's functions directly,
against the isolated test database (never the real one - see the `session_scope`
monkeypatch below).
"""

from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app import cli
from app.database.models import User

pytestmark = pytest.mark.integration


@contextmanager
def _scoped(sessions: sessionmaker[Session]) -> Iterator[Session]:
    """Mirrors app.database.session.session_scope's commit/rollback/close contract,
    bound to the test database instead of the real one."""
    db = sessions()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@pytest.fixture(autouse=True)
def _use_test_database(
    monkeypatch: pytest.MonkeyPatch, session_factory: sessionmaker[Session]
) -> None:
    monkeypatch.setattr(cli, "session_scope", lambda: _scoped(session_factory))


def _make_user(session_factory: sessionmaker[Session], email: str) -> None:
    with session_factory() as db:
        db.add(User(email=email, password_hash="argon2id$placeholder"))
        db.commit()


def test_grant_then_revoke(
    session_factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
) -> None:
    _make_user(session_factory, "future-admin@example.com")

    assert cli.main(["grant-platform-admin", "Future-Admin@example.com"]) == 0
    assert "Granted" in capsys.readouterr().out
    with session_factory() as db:
        user = db.scalars(select(User).where(User.email == "future-admin@example.com")).one()
        assert user.is_platform_admin is True

    assert cli.main(["list-platform-admins"]) == 0
    assert "future-admin@example.com" in capsys.readouterr().out

    assert cli.main(["revoke-platform-admin", "future-admin@example.com"]) == 0
    with session_factory() as db:
        user = db.scalars(select(User).where(User.email == "future-admin@example.com")).one()
        assert user.is_platform_admin is False


def test_grant_is_idempotent_and_reports_unknown_emails(
    session_factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
) -> None:
    _make_user(session_factory, "admin@example.com")
    assert cli.main(["grant-platform-admin", "admin@example.com"]) == 0
    capsys.readouterr()
    assert cli.main(["grant-platform-admin", "admin@example.com"]) == 0
    assert "already a platform admin" in capsys.readouterr().out

    assert cli.main(["grant-platform-admin", "nobody@example.com"]) == 1
    assert "No account found" in capsys.readouterr().err


def test_list_with_no_platform_admins(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["list-platform-admins"]) == 0
    assert "No platform admins yet." in capsys.readouterr().out


def test_grant_records_an_audit_entry_with_no_actor(session_factory: sessionmaker[Session]) -> None:
    from app.database.models import AuditLog

    _make_user(session_factory, "admin@example.com")
    cli.main(["grant-platform-admin", "admin@example.com"])
    with session_factory() as db:
        entry = db.scalars(
            select(AuditLog).where(AuditLog.action == "platform.admin_granted")
        ).one()
        assert entry.actor_user_id is None  # operator action via shell access, no session
        assert entry.organization_id is None
        assert entry.details == {"email": "admin@example.com"}


def test_rotate_mailbox_keys_re_encrypts_with_the_first_key(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: sessionmaker[Session],
    capsys: pytest.CaptureFixture[str],
) -> None:
    from app.core import crypto
    from app.database.models import (
        AiSettings,
        InboxAccount,
        PlatformAiSettings,
        PlatformOAuthClient,
    )
    from app.database.models.enums import AiMode, AiProvider, InboxProvider
    from tests.test_inbox_foundations import KEY_A, KEY_B, _mailbox, _org, keys

    with session_factory() as db:
        org = _org(db, "rotating")
        _mailbox(db, org, "kept@example.com").credentials_encrypted = crypto.encrypt(
            "pw", keys(KEY_A)
        )
        _mailbox(db, org, "lost@example.com").credentials_encrypted = b"not-a-token"
        db.add(
            AiSettings(
                organization_id=org.id,
                mode=AiMode.OWN,
                provider=AiProvider.OPENAI,
                model="gpt-x",
                api_key_encrypted=crypto.encrypt("sk-own", keys(KEY_A)),
            )
        )
        db.add(
            PlatformAiSettings(
                provider=AiProvider.ANTHROPIC,
                model="claude-x",
                api_key_encrypted=crypto.encrypt("sk-platform", keys(KEY_A)),
            )
        )
        for provider, secret in (
            (InboxProvider.GOOGLE, "GOCSPX-x"),
            (InboxProvider.MICROSOFT, "ms-x"),
        ):
            db.add(
                PlatformOAuthClient(
                    provider=provider,
                    client_id=f"{provider}-client",
                    client_secret_encrypted=crypto.encrypt(secret, keys(KEY_A)),
                )
            )
        db.commit()

    monkeypatch.setattr(crypto, "get_settings", lambda: keys(KEY_B, KEY_A))
    assert cli.main(["rotate-mailbox-keys"]) == 1  # one mailbox matches no key
    out = capsys.readouterr()
    assert "Re-encrypted 1 mailbox(es), 2 AI key(s) and 2 OAuth client secret(s)" in out.out
    assert "lost@example.com" in out.err
    with session_factory() as db:
        ai_key = db.scalars(select(AiSettings.api_key_encrypted)).one()
        platform_key = db.scalars(select(PlatformAiSettings.api_key_encrypted)).one()
        secrets = db.scalars(
            select(PlatformOAuthClient.client_secret_encrypted).order_by(
                PlatformOAuthClient.provider
            )
        ).all()
    assert ai_key is not None and crypto.decrypt(ai_key, keys(KEY_B)) == "sk-own"
    assert crypto.decrypt(platform_key, keys(KEY_B)) == "sk-platform"
    assert [crypto.decrypt(s, keys(KEY_B)) for s in secrets] == ["GOCSPX-x", "ms-x"]

    with session_factory() as db:
        token = db.scalars(
            select(InboxAccount.credentials_encrypted).where(
                InboxAccount.email_address == "kept@example.com"
            )
        ).one()
    assert crypto.decrypt(token, keys(KEY_B)) == "pw"  # the old key can now be dropped
