"""Production refuses to start with placeholder or weak settings (Phase 8)."""

import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from app.core.config import Settings

SAFE = {
    "app_env": "production",
    "app_secret_key": "a" * 40,
    "reporting_token_secret": "b" * 40,
    "database_url": "postgresql+psycopg://dmarc:strong-password@postgres:5432/dmarc",
    "redis_url": "redis://redis:6379/0",
    "frontend_base_url": "https://app.example.com",
    "smtp_host": "smtp.example.com",
    "mailbox_encryption_keys": Fernet.generate_key().decode(),
}


def make(**overrides: object) -> Settings:
    return Settings(_env_file=None, **{**SAFE, **overrides})  # type: ignore[arg-type]


def test_safe_production_settings_load() -> None:
    assert make().is_production


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"app_secret_key": "replace-me"}, "APP_SECRET_KEY"),
        ({"reporting_token_secret": "short"}, "REPORTING_TOKEN_SECRET"),
        ({"reporting_token_secret": "a" * 40}, "must be different"),
        ({"database_url": "postgresql+psycopg://dmarc:replace-me@postgres/dmarc"}, "DATABASE_URL"),
        ({"frontend_base_url": "http://app.example.com"}, "FRONTEND_BASE_URL"),
        ({"session_cookie_secure": False}, "SESSION_COOKIE_SECURE"),
        ({"smtp_host": ""}, "SMTP_HOST"),
        ({"mailbox_encryption_keys": ""}, "MAILBOX_ENCRYPTION_KEYS"),
        ({"mailbox_encryption_keys": "replace-me"}, "MAILBOX_ENCRYPTION_KEYS"),
        ({"turnstile_site_key": "k", "turnstile_secret_key": ""}, "TURNSTILE_SECRET_KEY"),
    ],
)
def test_unsafe_production_settings_are_refused(overrides: dict[str, object], message: str) -> None:
    with pytest.raises(ValidationError, match=message) as info:
        make(**overrides)
    assert "strong-password" not in str(info.value)  # never echo secret values


def test_development_is_not_checked() -> None:
    assert not make(app_env="development", app_secret_key="replace-me", smtp_host="").is_production
