from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, RedisDsn, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.database.models.enums import AiProvider

_REPO_ROOT = Path(__file__).resolve().parents[3]
# Repository root .env (backend/app/core/config.py -> repo root)
_ROOT_ENV = _REPO_ROOT / ".env"

_MB = 1024 * 1024
MIN_PRODUCTION_SECRET_LENGTH = 32


def fernet_keys(value: str) -> list[str]:
    return [key.strip() for key in value.split(",") if key.strip()]


def valid_fernet_keys(value: str) -> bool:
    """True when `value` is one or more comma-separated Fernet keys."""
    from cryptography.fernet import Fernet

    keys = fernet_keys(value)
    try:
        for key in keys:
            Fernet(key)
    except ValueError:
        return False
    return bool(keys)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_ROOT_ENV,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    # auto = JSON lines in production, readable text elsewhere.
    log_format: Literal["auto", "json", "text"] = "auto"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    app_secret_key: SecretStr
    database_url: SecretStr
    redis_url: RedisDsn

    # --- Reporting addresses (Phase 3) ---
    # The shared address until a platform admin sets one (app/services/reporting_addresses.py).
    reporting_domain: str = "reports.example-saas.com"
    reporting_local_part: str = Field(default="reports", pattern=r"^[a-z0-9][a-z0-9.-]{0,30}$")
    # Dedicated key for deriving per-endpoint tokens. Changing it changes every
    # address shown in the UI, so treat it as long-lived.
    reporting_token_secret: SecretStr

    # --- DNS (Phase 3) ---
    dns_timeout_seconds: float = Field(default=5.0, gt=0, le=30)
    dns_recheck_interval_minutes: int = Field(default=360, ge=5)

    # --- Central mailbox (Phase 4) ---
    imap_host: str = ""
    imap_port: int = Field(default=993, ge=1, le=65535)
    imap_username: str = ""
    imap_password: SecretStr = SecretStr("")
    imap_folder: str = "INBOX"
    # Header the mail provider adds with the actual envelope recipient. Only the
    # top-most instance is trusted. Must match the provider (see DEVELOPMENT.md).
    imap_recipient_header: str = "Delivered-To"
    imap_max_messages_per_poll: int = Field(default=100, ge=1, le=1000)
    mailbox_poll_interval_seconds: int = Field(default=60, ge=10)

    # --- Ingestion limits (Phase 4) ---
    max_email_size_mb: int = Field(default=25, ge=1)
    max_attachment_size_mb: int = Field(default=15, ge=1)
    max_attachments_per_email: int = Field(default=20, ge=1)
    max_decompressed_size_mb: int = Field(default=100, ge=1)
    max_compression_ratio: int = Field(default=200, ge=10)
    max_zip_members: int = Field(default=5, ge=1)
    max_ingestion_attempts: int = Field(default=5, ge=1)
    storage_dir: Path = _REPO_ROOT / "data" / "storage"
    # Touched by the collector on every loop; its container health check reads the age.
    collector_heartbeat_file: Path | None = None
    raw_report_retention_days: int = Field(default=90, ge=0)

    cors_origins: list[str] = ["http://localhost:3000"]

    # --- Authentication and sessions (Phase 2) ---
    frontend_base_url: str = "http://localhost:3000"  # used to build links in emails
    session_cookie_name: str = "dmarc_session"
    csrf_cookie_name: str = "dmarc_csrf"
    # None = Secure cookies everywhere except APP_ENV=development
    session_cookie_secure: bool | None = None
    session_idle_timeout_hours: int = Field(default=72, ge=1)
    session_max_age_days: int = Field(default=14, ge=1)
    email_verification_ttl_hours: int = Field(default=48, ge=1)
    password_reset_ttl_minutes: int = Field(default=60, ge=5)
    invitation_ttl_days: int = Field(default=7, ge=1)

    # Cloudflare Turnstile: a check on the sign-up form that the visitor is a person
    # (app/services/turnstile.py). Both empty = no check.
    turnstile_site_key: str = ""
    turnstile_secret_key: SecretStr = SecretStr("")

    # --- Outgoing email (Phase 2) ---
    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str = ""
    smtp_password: SecretStr = SecretStr("")
    smtp_from_address: str = "no-reply@example-saas.com"
    # Development only, when SMTP_HOST is empty: emails are written here as .eml files.
    email_outbox_dir: Path = _REPO_ROOT / "data" / "outbox"

    # --- Support chat ---
    # Each customer message is emailed to SUPPORT_EMAIL_ADDRESS (the team's inbox) with
    # Reply-To SUPPORT_REPLY_ADDRESS (default: the same). The app reads replies from that
    # mailbox over IMAP and shows them in the chat. Empty address = nothing is emailed;
    # empty SUPPORT_IMAP_HOST = replies are not read. The app marks what it reads as
    # read, so nobody should read the reply mailbox in a mail client.
    support_email_address: str = ""
    support_reply_address: str = ""
    support_imap_host: str = ""
    support_imap_port: int = Field(default=993, ge=1, le=65535)
    support_imap_username: str = ""
    support_imap_password: SecretStr = SecretStr("")
    support_imap_folder: str = "INBOX"
    support_reply_hours: int = Field(default=4, ge=1)

    # --- Master inbox (customers' own mailboxes) ---
    # Fernet keys, comma-separated, that encrypt mailbox passwords and tokens in the
    # database (app/core/crypto.py). The first one encrypts; all of them decrypt, so a new
    # key goes first and `python -m app.cli rotate-mailbox-keys` re-encrypts with it.
    mailbox_encryption_keys: SecretStr = SecretStr("")
    # How far back a connected mailbox is copied; older mail ages out of the copy.
    inbox_history_days: int = Field(default=90, ge=1, le=365)
    # Google sign-in for Gmail and Google Workspace mailboxes: an OAuth client (type Web
    # application) in Google Cloud with the Gmail API on, scope https://mail.google.com/
    # and the redirect URI {FRONTEND_BASE_URL}/api/v1/inbox/oauth/google/callback.
    # A client saved by a platform admin (Platform → Settings → Google APIs) replaces these.
    # Neither = the "Connect with Google" button is hidden.
    google_oauth_client_id: str = ""
    google_oauth_client_secret: SecretStr = SecretStr("")
    # Microsoft sign-in for Microsoft 365 mailboxes: an app registered in Microsoft Entra for
    # accounts in any organizational directory, with a client secret, the delegated
    # permissions offline_access, IMAP.AccessAsUser.All, Mail.Send and User.Read, and the
    # redirect URI (type Web) {FRONTEND_BASE_URL}/api/v1/inbox/oauth/microsoft/callback.
    # An app saved by a platform admin (Platform → Settings → Microsoft Entra) replaces these.
    # Neither = the "Connect with Microsoft" button is hidden.
    microsoft_oauth_client_id: str = ""
    microsoft_oauth_client_secret: SecretStr = SecretStr("")
    # "Inbox Fairy AI": the key that summarizes replies for organizations that choose it,
    # counted against their plan's monthly limit. A key saved by a platform admin
    # (Platform → Settings) replaces these. With neither, only their own keys can be used.
    ai_platform_provider: AiProvider = AiProvider.ANTHROPIC
    ai_platform_model: str = "claude-sonnet-5-5"
    ai_platform_api_key: SecretStr = SecretStr("")

    # --- Razorpay (billing) ---
    # Empty = online payments off: free plans and manual assignment still work, and
    # buying a paid plan answers 503. Test keys start with rzp_test_.
    razorpay_key_id: str = ""
    razorpay_key_secret: SecretStr = SecretStr("")
    # Set in Razorpay Dashboard -> Webhooks; distinct from the key secret.
    razorpay_webhook_secret: SecretStr = SecretStr("")

    @model_validator(mode="after")
    def _check_production(self) -> "Settings":
        """Refuse to start in production with unsafe settings. Messages name the setting,
        never its value."""
        if not self.is_production:
            return self
        problems = []
        secrets = {
            "APP_SECRET_KEY": self.app_secret_key.get_secret_value(),
            "REPORTING_TOKEN_SECRET": self.reporting_token_secret.get_secret_value(),
        }
        for name, value in secrets.items():
            if "replace-me" in value or len(value) < MIN_PRODUCTION_SECRET_LENGTH:
                problems.append(f"{name} must be a random value of at least 32 characters")
        if len(set(secrets.values())) < len(secrets):
            problems.append("APP_SECRET_KEY and REPORTING_TOKEN_SECRET must be different")
        if "replace-me" in self.database_url.get_secret_value():
            problems.append("DATABASE_URL still contains the placeholder password")
        if not self.frontend_base_url.startswith("https://"):
            problems.append("FRONTEND_BASE_URL must start with https://")
        if not self.cookies_secure:
            problems.append("SESSION_COOKIE_SECURE must not be false")
        if not self.smtp_host:
            problems.append("SMTP_HOST is required (verification and reset emails)")
        if bool(self.turnstile_site_key) != bool(self.turnstile_secret_key.get_secret_value()):
            problems.append("TURNSTILE_SITE_KEY and TURNSTILE_SECRET_KEY must be set together")
        if not valid_fernet_keys(self.mailbox_encryption_keys.get_secret_value()):
            problems.append(
                "MAILBOX_ENCRYPTION_KEYS must hold one or more keys made with "
                '`python3 -c "import base64, os; '
                'print(base64.urlsafe_b64encode(os.urandom(32)).decode())"`'
            )
        if problems:
            raise ValueError("Unsafe production settings: " + "; ".join(problems))
        return self

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def cookies_secure(self) -> bool:
        if self.session_cookie_secure is not None:
            return self.session_cookie_secure
        return self.app_env != "development"

    @property
    def max_email_bytes(self) -> int:
        return self.max_email_size_mb * _MB

    @property
    def max_attachment_bytes(self) -> int:
        return self.max_attachment_size_mb * _MB

    @property
    def max_decompressed_bytes(self) -> int:
        return self.max_decompressed_size_mb * _MB


@lru_cache
def get_settings() -> Settings:
    return Settings()
