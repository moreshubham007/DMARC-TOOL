"""Replies from Microsoft 365 mailboxes, sent through Microsoft Graph: they leave from
Microsoft's servers and Exchange files them in Sent Items, as if sent in Outlook.

Failures raise the SMTP errors (app/inbox/smtp.py), so a reply fails the same way whichever
way it goes out.
"""

import base64

import httpx

from app.database.models import InboxAccount
from app.inbox import oauth
from app.inbox.smtp import SmtpAuthError, SmtpError, SmtpRefusedError, SmtpUnsureError

SEND_URL = f"{oauth.GRAPH_API}/sendMail"


def send(account: InboxAccount, recipients: list[str], raw: bytes) -> list[str]:
    """Send `raw` from the mailbox. Graph takes the recipients from its To and Cc and reports
    failed deliveries later, by email, so none are refused here."""
    del recipients
    body = base64.b64encode(raw)  # Graph takes MIME as base64 text
    try:
        resp = _post(oauth.access_token(account, api=True), body)
        if resp.status_code == 401:  # the token ended early: once more with a new one
            resp = _post(oauth.access_token(account, api=True, fresh=True), body)
    except oauth.OAuthGrantError as exc:
        raise SmtpAuthError(str(exc)) from exc
    except oauth.OAuthError as exc:
        raise SmtpError(str(exc)) from exc
    if resp.status_code == 202:
        return []
    why = oauth.api_error(resp)
    if resp.status_code == 401:
        raise SmtpAuthError(f"Microsoft refused the mailbox's sign-in ({why}).")
    if resp.status_code in (400, 403):  # a message Exchange won't send, no right to send…
        raise SmtpRefusedError(f"Microsoft refused the message ({why}).")
    raise SmtpError(f"Microsoft didn't take the message ({why}).")  # 429: too many, for now


def _post(token: str, body: bytes) -> httpx.Response:
    try:
        with oauth.http() as client:
            return client.post(
                SEND_URL,
                content=body,
                headers={"Authorization": f"Bearer {token}", "Content-Type": "text/plain"},
            )
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        raise SmtpError(f"Couldn't reach Microsoft: {exc}") from exc
    except httpx.HTTPError as exc:
        raise SmtpUnsureError(f"Lost the connection to Microsoft: {exc}") from exc
