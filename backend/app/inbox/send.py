"""Sends mail from a connected mailbox, the way its provider takes mail."""

from app.database.models import InboxAccount
from app.database.models.enums import InboxProvider
from app.inbox import gmail, graph, smtp
from app.inbox.reply import Mail


def send(account: InboxAccount, mail: Mail) -> list[str]:
    """Returns the recipients the server refused. Raises the errors in app/inbox/smtp.py.

    Gmail and Graph take the recipients, Bcc too, from the message's headers and drop Bcc
    before delivering it; an SMTP server is given them, and the message without Bcc.
    """
    if account.provider == InboxProvider.GOOGLE:
        return gmail.send(account, mail.recipients, mail.raw)
    if account.provider == InboxProvider.MICROSOFT:
        return graph.send(account, mail.recipients, mail.raw)
    return smtp.send(account, mail.recipients, mail.delivered)
