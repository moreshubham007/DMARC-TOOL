"""SMTP for connected IMAP mailboxes: TLS on 465 or STARTTLS on 587, to an address the SSRF
guard checked (app/inbox/hosts.py). The certificate is verified against the server's name.
"""

import smtplib
import socket
import ssl

from app.inbox.hosts import connect_any
from app.inbox.imap_client import reason

TIMEOUT_SECONDS = 30.0


class SmtpError(Exception):
    """A network or protocol failure. The message is safe to show the mailbox's users."""


class SmtpAuthError(SmtpError):
    """The server refused the sign-in."""


class _PinnedSMTP(smtplib.SMTP):
    def __init__(self, host: str, addresses: list[str], port: int) -> None:
        self._addresses = addresses
        super().__init__(host, port, timeout=TIMEOUT_SECONDS)

    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        return connect_any(self._addresses, port, timeout)


class _PinnedSMTP_SSL(smtplib.SMTP_SSL):
    def __init__(self, host: str, addresses: list[str], port: int, context: ssl.SSLContext) -> None:
        self._addresses = addresses
        super().__init__(host, port, timeout=TIMEOUT_SECONDS, context=context)

    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        sock = connect_any(self._addresses, port, timeout)
        return self.context.wrap_socket(sock, server_hostname=host)


def open_smtp(
    host: str,
    addresses: list[str],
    port: int,
    *,
    username: str,
    password: str,
    context: ssl.SSLContext | None = None,
) -> smtplib.SMTP:
    """A signed-in SMTP connection. Port 587 must offer STARTTLS: mail never goes in clear."""
    context = context or ssl.create_default_context()
    smtp: smtplib.SMTP | None = None
    try:
        if port == 465:
            smtp = _PinnedSMTP_SSL(host, addresses, port, context)
        else:
            smtp = _PinnedSMTP(host, addresses, port)
            smtp.starttls(context=context)
        smtp.login(username, password)
        return smtp
    except smtplib.SMTPAuthenticationError as exc:
        _close(smtp)
        raise SmtpAuthError(
            f"{host} refused the sign-in for sending ({reason(exc.smtp_error)}). "
            "Check the username and the app password."
        ) from exc
    except smtplib.SMTPNotSupportedError as exc:
        _close(smtp)
        raise SmtpError(f"{host} doesn't offer encryption or sign-in on port {port}.") from exc
    except (smtplib.SMTPException, OSError) as exc:
        _close(smtp)
        raise SmtpError(f"Couldn't connect to {host} on port {port}: {reason(exc)}") from exc


def _close(smtp: smtplib.SMTP | None) -> None:
    if smtp is not None:
        try:
            smtp.close()
        except OSError:
            pass


def check_login(
    host: str, addresses: list[str], port: int, *, username: str, password: str
) -> None:
    smtp = open_smtp(host, addresses, port, username=username, password=password)
    try:
        smtp.quit()
    except (smtplib.SMTPException, OSError):
        pass
