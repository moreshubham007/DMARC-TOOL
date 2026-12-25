"""Outgoing transactional email (verification, password reset, invitations, the monthly
summary).

- SMTP with STARTTLS when SMTP_HOST is set.
- Development without SMTP: each email is written to EMAIL_OUTBOX_DIR as a .eml file.
  Links contain tokens, so emails are never written to logs.
"""

import logging
import smtplib
import ssl
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Protocol

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class OutgoingEmail:
    to: str
    subject: str
    body: str
    reply_to: str | None = None


class EmailSender(Protocol):
    def send(self, email: OutgoingEmail) -> None: ...


def _build(email: OutgoingEmail, sender: str) -> EmailMessage:
    message = EmailMessage()
    message["From"] = sender
    message["To"] = email.to
    message["Subject"] = email.subject
    if email.reply_to:
        message["Reply-To"] = email.reply_to
    message.set_content(email.body)
    return message


class SmtpEmailSender:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def send(self, email: OutgoingEmail) -> None:
        s = self._settings
        context = ssl.create_default_context()
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=30) as smtp:
            smtp.starttls(context=context)
            if s.smtp_username:
                smtp.login(s.smtp_username, s.smtp_password.get_secret_value())
            smtp.send_message(_build(email, s.smtp_from_address))


class FileOutboxSender:
    """Development only. Writes each email to <outbox>/<uuid>.eml (gitignored)."""

    def __init__(self, outbox: Path, sender: str) -> None:
        self._outbox = outbox
        self._sender = sender

    def send(self, email: OutgoingEmail) -> None:
        self._outbox.mkdir(parents=True, exist_ok=True)
        path = self._outbox / f"{uuid.uuid4()}.eml"
        path.write_bytes(_build(email, self._sender).as_bytes())
        logger.info("Development email written to outbox", extra={"file": path.name})


class EmailNotConfiguredError(RuntimeError):
    pass


def get_email_sender() -> EmailSender:
    settings = get_settings()
    if settings.smtp_host:
        return SmtpEmailSender(settings)
    if settings.app_env == "development":
        return FileOutboxSender(settings.email_outbox_dir, settings.smtp_from_address)
    raise EmailNotConfiguredError("SMTP_HOST must be set outside development")


def send_safely(sender: EmailSender, email: OutgoingEmail) -> None:
    """Used from background tasks: a mail failure must not break the request flow."""
    try:
        sender.send(email)
    except Exception as exc:
        logger.error("Sending email failed: %s", type(exc).__name__)


# --- message builders ----------------------------------------------------------------


def _link(path: str, token: str) -> str:
    return f"{get_settings().frontend_base_url.rstrip('/')}{path}?token={token}"


def verification_email(to: str, token: str) -> OutgoingEmail:
    hours = get_settings().email_verification_ttl_hours
    return OutgoingEmail(
        to,
        "Verify your email address",
        "Confirm your email address to finish setting up your Inbox Fairy account:\n\n"
        f"{_link('/verify-email', token)}\n\n"
        f"This link expires in {hours} hours. If you did not sign up, ignore this email.",
    )


def already_registered_email(to: str) -> OutgoingEmail:
    return OutgoingEmail(
        to,
        "You already have an account",
        "Someone (hopefully you) tried to sign up with this email address, but an account "
        "already exists. You can sign in, or reset your password here:\n\n"
        f"{get_settings().frontend_base_url.rstrip('/')}/forgot-password\n",
    )


def password_reset_email(to: str, token: str) -> OutgoingEmail:
    minutes = get_settings().password_reset_ttl_minutes
    return OutgoingEmail(
        to,
        "Reset your password",
        "Use this link to choose a new password:\n\n"
        f"{_link('/reset-password', token)}\n\n"
        f"This link expires in {minutes} minutes and can be used once. "
        "If you did not ask for a reset, ignore this email; your password is unchanged.",
    )


def account_created_email(to: str, token: str, days: int) -> OutgoingEmail:
    return OutgoingEmail(
        to,
        "Your Inbox Fairy account",
        "An administrator created an Inbox Fairy account for this email address. "
        "Choose your password to start using it:\n\n"
        f"{_link('/reset-password', token)}\n\n"
        f"This link expires in {days} days and can be used once. Afterwards, use "
        "'Forgot password?' on the sign-in page to get a new one.",
    )


def trial_ending_email(to: str, organization_name: str, ends_at: datetime) -> OutgoingEmail:
    billing = f"{get_settings().frontend_base_url.rstrip('/')}/settings/billing"
    return OutgoingEmail(
        to,
        f"Your Inbox Fairy trial ends on {ends_at:%d %b %Y}",
        f"The free trial for {organization_name} ends on {ends_at:%d %b %Y}.\n\n"
        "After that, the free tier allows 1 domain, 1 member and 1 mailbox. Nothing is "
        "deleted: your domains, reports and mailboxes stay, but you cannot add more.\n\n"
        f"To keep everything unlimited, choose a plan here:\n\n{billing}\n",
    )


def invitation_email(to: str, organization_name: str, role: str, token: str) -> OutgoingEmail:
    days = get_settings().invitation_ttl_days
    return OutgoingEmail(
        to,
        f"You are invited to {organization_name}",
        f"You have been invited to join {organization_name} on Inbox Fairy as {role}.\n\n"
        f"{_link('/accept-invitation', token)}\n\n"
        f"Sign in (or create an account with this email address) to accept. "
        f"The invitation expires in {days} days.",
    )


def monthly_summary_email(
    to: str, organization_name: str, month: date, summary: str
) -> OutgoingEmail:
    base = get_settings().frontend_base_url.rstrip("/")
    return OutgoingEmail(
        to,
        f"{organization_name}: DMARC summary for {month:%B %Y}",
        f"{summary}\n\nEvery report is on your dashboard:\n\n{base}/dashboard\n\n"
        f"You get this email as an owner or admin of {organization_name}. An owner or admin "
        f"can turn it off under Settings → AI:\n\n{base}/settings/ai\n",
    )
