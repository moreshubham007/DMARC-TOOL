"""Mail from Google mailboxes, sent through the Gmail API: it leaves from Google's servers
and Google files it in Sent, as if sent in Gmail.

Failures raise the SMTP errors (app/inbox/smtp.py), so mail fails the same way whichever
way it goes out.
"""

import json
import logging
import re
import uuid
from email import policy
from email.parser import BytesHeaderParser

import httpx

from app.database.models import InboxAccount
from app.inbox import oauth
from app.inbox.smtp import SmtpAuthError, SmtpError, SmtpRefusedError, SmtpUnsureError

logger = logging.getLogger(__name__)
_MESSAGE_ID = re.compile(r"<([^<>\s]+)>")
# Uploads take messages of up to 35 MB; the plain endpoint, far less.
GMAIL_UPLOAD = oauth.GMAIL_API.replace("/gmail/v1/", "/upload/gmail/v1/")


def send(account: InboxAccount, recipients: list[str], raw: bytes) -> list[str]:
    """Send `raw` from the mailbox. Gmail takes the recipients from its To, Cc and Bcc and
    reports failed deliveries later, by email, so none are refused here."""
    del recipients
    try:
        token = oauth.access_token(account, api=True)
        metadata = {"threadId": thread} if (thread := _thread_id(token, raw)) else {}
        resp = _post(token, metadata, raw)
        if resp.status_code == 401:  # the token ended early: once more with a new one
            resp = _post(oauth.access_token(account, api=True, fresh=True), metadata, raw)
    except oauth.OAuthGrantError as exc:
        raise SmtpAuthError(str(exc)) from exc
    except oauth.OAuthError as exc:
        raise SmtpError(str(exc)) from exc
    if resp.status_code == 200:
        return []
    why = oauth.api_error(resp)
    if resp.status_code == 401:
        raise SmtpAuthError(f"Google refused the mailbox's sign-in ({why}).")
    if resp.status_code in (400, 403):  # a header Gmail won't send, a sending limit…
        raise SmtpRefusedError(f"Gmail refused the message ({why}).")
    raise SmtpError(f"Gmail didn't take the message ({why}).")


def _post(token: str, metadata: dict[str, str], raw: bytes) -> httpx.Response:
    """A multipart upload: the metadata (the thread), then the message."""
    boundary = uuid.uuid4().hex  # random, so no message contains it

    def part(content_type: str) -> bytes:
        return f"--{boundary}\r\nContent-Type: {content_type}\r\n\r\n".encode()

    body = b"".join(
        (
            part("application/json; charset=UTF-8"),
            json.dumps(metadata).encode(),
            b"\r\n",
            part("message/rfc822"),
            raw,
            f"\r\n--{boundary}--\r\n".encode(),
        )
    )
    try:
        with oauth.http() as client:
            return client.post(
                f"{GMAIL_UPLOAD}/messages/send",
                params={"uploadType": "multipart"},
                content=body,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": f"multipart/related; boundary={boundary}",
                },
            )
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        raise SmtpError(f"Couldn't reach Gmail: {exc}") from exc
    except httpx.HTTPError as exc:
        raise SmtpUnsureError(f"Lost the connection to Gmail: {exc}") from exc


def _thread_id(token: str, raw: bytes) -> str | None:
    """The Gmail thread of the message answered: Gmail puts a reply in the sender's
    conversation only when told which one. Best effort: without it the reply still goes."""
    headers = BytesHeaderParser(policy=policy.default).parsebytes(raw)  # unfolds long ids
    parent = _MESSAGE_ID.search(str(headers.get("In-Reply-To", "")))
    if parent is None:
        return None
    try:
        with oauth.http() as client:
            resp = client.get(
                f"{oauth.GMAIL_API}/messages",
                params={"q": f"rfc822msgid:{parent.group(1)}", "maxResults": "1"},
                headers={"Authorization": f"Bearer {token}"},
            )
        thread = resp.json()["messages"][0]["threadId"] if resp.status_code == 200 else None
    except (httpx.HTTPError, ValueError, LookupError, TypeError) as exc:
        logger.info("Could not find the Gmail thread of a reply: %s", exc)
        return None
    return thread if isinstance(thread, str) else None
