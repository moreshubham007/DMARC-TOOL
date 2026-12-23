"""Sends a reply from a connected mailbox, the way its provider takes mail."""

from app.database.models import InboxAccount
from app.database.models.enums import InboxProvider
from app.inbox import gmail, graph, smtp


def send(account: InboxAccount, recipients: list[str], raw: bytes) -> list[str]:
    """Returns the recipients the server refused. Raises the errors in app/inbox/smtp.py."""
    if account.provider == InboxProvider.GOOGLE:
        return gmail.send(account, recipients, raw)
    if account.provider == InboxProvider.MICROSOFT:
        return graph.send(account, recipients, raw)
    return smtp.send(account, recipients, raw)
