"""Google mailboxes: signing in (OAuth with PKCE), access tokens, IMAP with XOAUTH2 and
mail sent through the Gmail API. Google is faked with httpx.MockTransport."""

import base64
import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select, update

from app.api.v1.inbox import get_mail_server_check
from app.core import crypto
from app.database.models import AuditLog, InboxAccount, Organization, PlatformOAuthClient
from app.database.models.enums import InboxAccountStatus, InboxProvider
from app.inbox import gmail, imap_client, oauth, send
from app.inbox.imap_client import ImapAuthError, ImapClient
from app.inbox.reply import Mail
from app.inbox.smtp import SmtpAuthError, SmtpError, SmtpRefusedError
from app.services import sign_in_clients
from tests.conftest import ApiHarness
from tests.helpers import make_settings
from tests.test_domains_api import _join
from tests.test_inbox_api import FakeCheck, _connect
from tests.test_platform_admin_api import _promote

API = "/api/v1/inbox"
CALLBACK = f"{API}/oauth/google/callback"
GMAIL = urlsplit(oauth.GMAIL_API).path
UPLOAD = urlsplit(gmail.GMAIL_UPLOAD).path


def _mail(raw: bytes) -> Mail:
    """Mail as send.send takes it; Gmail must send `raw`, which keeps Bcc, never `delivered`."""
    return Mail("<m@x.example>", [], [], [], raw, delivered=b"not this")


def _uploaded(request: httpx.Request) -> dict[str, Any]:
    """A Gmail media upload, as the message it sends: {"raw": ..., "threadId": ...}."""
    assert request.url.params["uploadType"] == "multipart"
    kind, _, boundary = request.headers["Content-Type"].partition("; boundary=")
    assert kind == "multipart/related"
    _, metadata, media, end = request.content.split(f"--{boundary}".encode())
    assert end == b"--\r\n"
    head, _, body = metadata.partition(b"\r\n\r\n")
    assert head == b"\r\nContent-Type: application/json; charset=UTF-8"
    media_head, _, raw = media.partition(b"\r\n\r\n")
    assert media_head == b"\r\nContent-Type: message/rfc822"
    sent = base64.urlsafe_b64encode(raw.removesuffix(b"\r\n")).decode()
    return {"raw": sent} | json.loads(body.removesuffix(b"\r\n"))


def _s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


class FakeGoogle:
    """Google's token endpoint and the parts of the Gmail API we use."""

    def __init__(self) -> None:
        self.clients = {"client-1": "secret-1"}  # OAuth client id -> its secret
        self.issued: dict[str, str] = {}  # refresh token -> the client it was made with
        self.email = "Sales@Gmail.com"
        self.scope = oauth.GOOGLE.scope
        self.codes: dict[str, str] = {}  # code -> the PKCE challenge it was issued for
        self.refreshes = 0
        self.refresh_error: str | None = None
        self.send_status = [200]  # the answers to sending, in turn
        self.sent: list[Any] = []
        self.down = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("connection refused", request=request)
        if str(request.url) == oauth.GOOGLE.token_url:
            return self._token({k: v[0] for k, v in parse_qs(request.content.decode()).items()})
        assert request.headers["Authorization"].startswith("Bearer access-")
        path = request.url.path.removeprefix(GMAIL)
        if path == "/profile":
            return httpx.Response(200, json={"emailAddress": self.email})
        if path == "/messages":
            found = request.url.params["q"] == "rfc822msgid:parent@client.example"
            return httpx.Response(
                200, json={"messages": [{"id": "m1", "threadId": "thread-9"}]} if found else {}
            )
        assert request.url.path == f"{UPLOAD}/messages/send"
        self.sent.append(_uploaded(request))
        status = self.send_status.pop(0)
        error = {"error": {"code": status, "message": "Invalid To header."}}
        return httpx.Response(status, json={"id": "s1"} if status == 200 else error)

    def _token(self, form: dict[str, str]) -> httpx.Response:
        if self.clients.get(form["client_id"]) != form["client_secret"]:
            return httpx.Response(
                401, json={"error": "invalid_client", "error_description": "Unauthorized"}
            )
        refused = {"error": "invalid_grant", "error_description": "Token has been expired."}
        if form["grant_type"] == "authorization_code":
            assert form["redirect_uri"] == oauth.redirect_uri(oauth.GOOGLE)
            if self.codes.get(form["code"]) != _s256(form.get("code_verifier", "")):
                return httpx.Response(400, json=refused)
            self.issued["refresh-1"] = form["client_id"]
            return httpx.Response(
                200,
                json={
                    "access_token": "access-0",
                    "expires_in": 3599,
                    "refresh_token": "refresh-1",
                    "scope": self.scope,
                    "token_type": "Bearer",
                },
            )
        assert form["grant_type"] == "refresh_token"
        if self.refresh_error:
            return httpx.Response(400, json=refused | {"error": self.refresh_error})
        if self.issued.get(form["refresh_token"], "client-1") != form["client_id"]:
            return httpx.Response(
                400, json={"error": "unauthorized_client", "error_description": "Unauthorized"}
            )
        self.refreshes += 1
        return httpx.Response(
            200, json={"access_token": f"access-{self.refreshes}", "expires_in": 3599}
        )


@pytest.fixture
def google(monkeypatch: pytest.MonkeyPatch) -> FakeGoogle:
    settings = make_settings(
        mailbox_encryption_keys=SecretStr(Fernet.generate_key().decode()),
        google_oauth_client_id="client-1",
        google_oauth_client_secret=SecretStr("secret-1"),
        microsoft_oauth_client_id="",  # whatever .env says
    )
    monkeypatch.setattr(crypto, "get_settings", lambda: settings)
    monkeypatch.setattr(oauth, "get_settings", lambda: settings)
    monkeypatch.setattr(sign_in_clients, "get_settings", lambda: settings)
    fake = FakeGoogle()
    monkeypatch.setattr(oauth, "transport", httpx.MockTransport(fake.handler))
    monkeypatch.setattr(oauth, "_tokens", {})
    return fake


def _start(client: TestClient, **body: str) -> dict[str, str]:
    """The sign-in page's parameters."""
    resp = client.post(f"{API}/oauth/google/start", json=body)
    assert resp.status_code == 200, resp.text
    url = urlsplit(resp.json()["url"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == oauth.GOOGLE.authorize_url
    return {k: v[0] for k, v in parse_qs(url.query).items()}


def _back(client: TestClient, **params: str) -> str:
    """Come back from Google: the outcome the Mailboxes page is told."""
    resp = client.get(CALLBACK, params=params, follow_redirects=False)
    assert resp.status_code == 303, resp.text
    return resp.headers["location"].removeprefix("/mailbox-sign-in?oauth=")


def _sign_in(client: TestClient, google: FakeGoogle, **body: str) -> tuple[str, dict[str, str]]:
    """Start, sign in at (fake) Google, and come back."""
    params = _start(client, **body)
    code = f"code-{len(google.codes)}"
    google.codes[code] = params["code_challenge"]
    return _back(client, code=code, state=params["state"]), params


def _audits(api: ApiHarness, action: str) -> int:
    with api.sessions() as db:
        return (
            db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == action))
            or 0
        )


@pytest.mark.integration
def test_signing_in_with_google_connects_the_mailbox(api: ApiHarness, google: FakeGoogle) -> None:
    owner = api.signup("owner@acme.example", "Acme")
    assert owner.get(f"{API}/oauth/providers").json() == ["google"]

    outcome, params = _sign_in(owner, google, sync_from="2026-12-01T00:00:00+00:00")
    assert outcome == "connected"
    assert {k: v for k, v in params.items() if k not in ("state", "code_challenge")} == {
        "client_id": "client-1",
        "redirect_uri": oauth.redirect_uri(oauth.GOOGLE),
        "response_type": "code",
        "scope": "https://mail.google.com/",
        "access_type": "offline",
        "prompt": "consent select_account",
        "code_challenge_method": "S256",
    }
    assert "client-1" not in params["state"]  # encrypted, and holds the PKCE verifier

    (mailbox,) = owner.get(f"{API}/accounts").json()
    assert mailbox["provider"] == "google" and mailbox["email_address"] == "sales@gmail.com"
    assert (mailbox["imap_host"], mailbox["imap_port"], mailbox["smtp_host"]) == (
        "imap.gmail.com",
        993,
        None,
    )
    assert mailbox["status"] == "syncing" and mailbox["has_access"] and mailbox["can_manage"]
    # Chosen before signing in, carried in the encrypted state.
    assert datetime.fromisoformat(mailbox["sync_from"]) == datetime(2026, 12, 1, tzinfo=UTC)
    with api.sessions() as db:
        account = db.get(InboxAccount, uuid.UUID(mailbox["id"]))
        assert account is not None
        assert crypto.decrypt(account.credentials_encrypted) == "refresh-1"
    assert _audits(api, "inbox.account_connected") == 1

    assert _sign_in(owner, google)[0] == "exists"
    assert _audits(api, "inbox.account_connected") == 1


@pytest.mark.integration
def test_sign_in_problems_come_back_as_outcomes(
    api: ApiHarness, google: FakeGoogle, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = api.signup("owner@acme.example", "Acme")
    assert _back(owner, error="access_denied") == "denied"
    assert _back(owner, error="admin_policy_enforced") == "blocked"
    assert _back(owner, code="c") == "failed"
    assert _back(owner, code="c", state="made-up") == "expired"

    params = _start(owner)
    google.codes["code-a"] = params["code_challenge"]
    analyst = _join(api, owner, "analyst@acme.example", "analyst")
    assert _back(analyst, code="code-a", state=params["state"]) == "expired"  # not theirs
    assert _back(owner, code="other", state=params["state"]) == "expired"  # Google refuses it
    google.scope = "https://www.googleapis.com/auth/gmail.readonly"  # unticked on Google's page
    assert _back(owner, code="code-a", state=params["state"]) == "scope"
    google.scope = oauth.GOOGLE.scope
    monkeypatch.setattr(oauth, "STATE_TTL_SECONDS", -1)
    assert _back(owner, code="code-a", state=params["state"]) == "expired"  # too late
    monkeypatch.setattr(oauth, "STATE_TTL_SECONDS", 600)
    google.down = True
    assert _back(owner, code="code-a", state=params["state"]) == "failed"
    with api.sessions() as db:
        assert db.scalar(select(func.count()).select_from(InboxAccount)) == 0

    viewer = _join(api, owner, "viewer@acme.example", "viewer")
    assert viewer.post(f"{API}/oauth/google/start", json={}).status_code == 403

    with api.sessions() as db:  # the free tier: one mailbox
        db.execute(update(Organization).values(trial_ends_at=datetime.now(UTC) - timedelta(days=1)))
        db.commit()
    google.down = False
    started = _start(owner)
    google.codes["code-b"] = started["code_challenge"]
    assert _sign_in(owner, google)[0] == "connected"
    full = owner.post(f"{API}/oauth/google/start", json={})
    assert full.status_code == 409 and "Your plan allows 1 mailbox" in full.json()["detail"]
    google.email = "ops@gmail.com"
    assert _back(owner, code="code-b", state=started["state"]) == "limit"


@pytest.mark.integration
def test_reconnecting_signs_in_to_the_same_google_account(
    api: ApiHarness, google: FakeGoogle
) -> None:
    owner = api.signup("owner@acme.example", "Acme")
    assert _sign_in(owner, google)[0] == "connected"
    (mailbox,) = owner.get(f"{API}/accounts").json()
    with api.sessions() as db:
        db.execute(
            update(InboxAccount).values(
                status=InboxAccountStatus.AUTH_FAILED, last_error="Google no longer accepts it."
            )
        )
        db.commit()
        before = db.scalars(select(InboxAccount.credentials_encrypted)).one()

    google.email = "someone.else@gmail.com"
    outcome, params = _sign_in(owner, google, account_id=mailbox["id"])
    assert (outcome, params["login_hint"]) == ("wrong_account", "sales@gmail.com")
    google.email = "SALES@gmail.com"
    assert _sign_in(owner, google, account_id=mailbox["id"])[0] == "reconnected"
    with api.sessions() as db:
        account = db.scalars(select(InboxAccount)).one()
        assert (account.status, account.last_error) == (InboxAccountStatus.SYNCING, None)
        assert account.credentials_encrypted != before
    assert _audits(api, "inbox.account_reconnected") == 1

    password = owner.post(
        f"{API}/accounts/{mailbox['id']}/reconnect",
        json={"imap_host": "imap.gmail.com", "password": "app-password"},
    )
    assert password.status_code == 400 and "signs in with Google" in password.json()["detail"]
    api.app.dependency_overrides[get_mail_server_check] = lambda: FakeCheck()
    imap = _connect(owner)
    wrong = owner.post(f"{API}/oauth/google/start", json={"account_id": imap["id"]})
    assert wrong.status_code == 400
    stranger = api.signup("owner@beta.example", "Beta")
    other = stranger.post(f"{API}/oauth/google/start", json={"account_id": mailbox["id"]})
    assert other.status_code == 404


@pytest.mark.integration
def test_without_keys_there_is_no_google_button(
    api: ApiHarness, google: FakeGoogle, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = api.signup("owner@acme.example", "Acme")
    unset = make_settings(google_oauth_client_id="", microsoft_oauth_client_id="")
    monkeypatch.setattr(oauth, "get_settings", lambda: unset)
    assert owner.get(f"{API}/oauth/providers").json() == []
    assert owner.post(f"{API}/oauth/google/start", json={}).status_code == 503


def _account(refresh_token: str) -> InboxAccount:
    return InboxAccount(
        id=uuid.uuid4(),
        provider=InboxProvider.GOOGLE,
        email_address="sales@gmail.com",
        imap_host="imap.gmail.com",
        imap_port=993,
        username="sales@gmail.com",
        credentials_encrypted=crypto.encrypt(refresh_token),
    )


def test_access_tokens_are_kept_until_they_near_their_end(
    google: FakeGoogle, monkeypatch: pytest.MonkeyPatch
) -> None:
    account = _account("refresh-1")
    assert oauth.access_token(account) == "access-1"
    assert oauth.access_token(account) == "access-1"  # from memory
    account.credentials_encrypted = crypto.encrypt("refresh-2")  # reconnected since
    assert oauth.access_token(account) == "access-2"
    monkeypatch.setattr(oauth, "REFRESH_EARLY_SECONDS", 3600)  # as if it ends within that
    assert oauth.access_token(account) == "access-3"
    google.refresh_error = "invalid_grant"
    with pytest.raises(oauth.OAuthGrantError, match=r"no longer accepts this sign-in \(Token"):
        oauth.access_token(account, fresh=True)


def test_google_mailboxes_sign_in_to_imap_with_a_token(
    google: FakeGoogle, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Conn:
        def __init__(self, *args: object) -> None:
            self.answers: list[object] = []

        def authenticate(self, mechanism: str, answer: Any) -> tuple[str, list[bytes]]:
            # Google's first challenge is empty; a refusal comes as a second one.
            self.answers = [mechanism, answer(b""), answer(b'{"status":"400"}')]
            return "OK", [b"Success"]

        def capability(self) -> tuple[str, list[bytes]]:
            return "OK", [b"IMAP4rev1 X-GM-EXT-1"]

    conn = Conn()
    monkeypatch.setattr(imap_client, "_PinnedIMAP4_SSL", lambda *args: conn)
    monkeypatch.setattr(imap_client, "public_addresses", lambda host, *_: (host, ["192.0.2.10"]))
    account = _account("refresh-1")
    assert isinstance(imap_client.open_mailbox(account), ImapClient)
    assert conn.answers == ["XOAUTH2", b"user=sales@gmail.com\x01auth=Bearer access-1\x01\x01", b""]

    google.refresh_error = "invalid_grant"
    account.credentials_encrypted = crypto.encrypt("revoked")
    with pytest.raises(ImapAuthError, match="no longer accepts.*Reconnect the mailbox"):
        imap_client.open_mailbox(account)
    # Made with another OAuth client, as after a platform admin changed it: also reconnect.
    google.refresh_error, google.issued["made-before"] = None, "client-0"
    account.credentials_encrypted = crypto.encrypt("made-before")
    with pytest.raises(ImapAuthError, match=r"no longer accepts.*\(Unauthorized\).*Reconnect"):
        imap_client.open_mailbox(account)


def test_mail_from_google_mailboxes_goes_through_gmail(google: FakeGoogle) -> None:
    account = _account("refresh-1")
    raw = (
        b"From: sales@gmail.com\r\nTo: ann@client.example\r\nSubject: Re: Hi\r\n"
        b"In-Reply-To:\r\n <parent@client.example>\r\n\r\nThanks\r\n"  # long ids are folded
    )
    assert send.send(account, _mail(raw)) == []
    assert google.sent == [{"raw": base64.urlsafe_b64encode(raw).decode(), "threadId": "thread-9"}]

    google.send_status = [401, 200]  # the token ended early: again with a new one
    assert send.send(account, _mail(b"To: ann@client.example\r\n\r\nHi\r\n")) == []
    assert google.refreshes == 2 and "threadId" not in google.sent[-1]

    for status, error, text in (
        ([400], SmtpRefusedError, r"Gmail refused the message \(Invalid To header\)"),
        ([500], SmtpError, "Gmail didn't take the message"),
        ([401, 401], SmtpAuthError, "Google refused the mailbox's sign-in"),
    ):
        google.send_status = status
        with pytest.raises(error, match=text):
            send.send(account, _mail(raw))
    google.down = True
    with pytest.raises(SmtpError, match="Couldn't reach Gmail"):
        send.send(account, _mail(raw))
    google.down, google.refresh_error = False, "invalid_grant"
    account.credentials_encrypted = crypto.encrypt("revoked")
    with pytest.raises(SmtpAuthError, match="no longer accepts this sign-in"):
        send.send(account, _mail(raw))


# ---------------------------------------------------------------- Platform → Settings → Google APIs

PLATFORM_URL = "/api/v1/platform/sign-in/google"
NEW_CLIENT = "123-abc.apps.googleusercontent.com"


def _platform_admin(api: ApiHarness) -> TestClient:
    admin = api.signup("root@platform.example", "Root")
    _promote(api, "root@platform.example")
    return admin


@pytest.mark.integration
def test_a_platform_admin_sets_up_google_sign_in_without_the_environment(
    api: ApiHarness, google: FakeGoogle, monkeypatch: pytest.MonkeyPatch
) -> None:
    unset = make_settings(google_oauth_client_id="", microsoft_oauth_client_id="")
    monkeypatch.setattr(oauth, "get_settings", lambda: unset)
    monkeypatch.setattr(sign_in_clients, "get_settings", lambda: unset)
    admin = _platform_admin(api)
    owner = api.signup("owner@acme.example", "Acme")
    assert owner.get(PLATFORM_URL).status_code == 403
    nothing = {
        "saved": False,
        "environment_client": False,
        "client_id": None,
        "redirect_uri": oauth.redirect_uri(oauth.GOOGLE),
        "scope": "https://mail.google.com/",
        "app_url": unset.frontend_base_url.rstrip("/"),
        "mailboxes": 0,
        "updated_at": None,
    }
    assert admin.get(PLATFORM_URL).json() == nothing
    assert owner.get(f"{API}/oauth/providers").json() == []
    no_client = {"client_id": None, "admin_consent_url": None}
    assert owner.get(f"{API}/oauth/google/client").json() == no_client

    body = {"client_id": NEW_CLIENT, "client_secret": "GOCSPX-new"}
    for wrong, why in (
        ({"client_id": "my-project-123"}, "isn't an OAuth client ID"),
        ({"client_secret": "GOCSPX-typo"}, "Google doesn't know this client ID and secret"),
        ({"client_secret": None}, "Paste the client secret"),
    ):
        refused = admin.put(PLATFORM_URL, json=body | wrong)
        assert refused.status_code == 400 and why in refused.json()["detail"], refused.text
    google.clients[NEW_CLIENT] = "GOCSPX-new"  # made in Google Cloud
    google.down = True
    down = admin.put(PLATFORM_URL, json=body)
    assert down.status_code == 400 and "Couldn't reach Google" in down.json()["detail"]
    assert admin.get(PLATFORM_URL).json()["saved"] is False  # saved only once Google knows it
    google.down = False

    saved = admin.put(PLATFORM_URL, json=body | {"client_id": f" {NEW_CLIENT} "})
    assert saved.status_code == 200, saved.text
    assert saved.json()["updated_at"] is not None
    assert saved.json() | {"updated_at": None} == nothing | {"saved": True, "client_id": NEW_CLIENT}
    assert "GOCSPX" not in saved.text + admin.get(PLATFORM_URL).text
    with api.sessions() as db:
        stored = db.scalars(select(PlatformOAuthClient.client_secret_encrypted)).one()
    assert b"GOCSPX" not in stored and crypto.decrypt(stored) == "GOCSPX-new"

    # Customers connect with it, and see the client ID their Workspace admin trusts.
    assert owner.get(f"{API}/oauth/providers").json() == ["google"]
    assert owner.get(f"{API}/oauth/google/client").json() == no_client | {"client_id": NEW_CLIENT}
    outcome, params = _sign_in(owner, google)
    assert (outcome, params["client_id"]) == ("connected", NEW_CLIENT)
    assert admin.get(PLATFORM_URL).json()["mailboxes"] == 1

    del google.clients[NEW_CLIENT]  # unchanged: saved again without asking Google
    kept = admin.put(PLATFORM_URL, json={"client_id": NEW_CLIENT})
    assert kept.status_code == 200 and kept.json()["client_id"] == NEW_CLIENT

    removed = admin.delete(PLATFORM_URL)
    assert removed.status_code == 200
    assert removed.json() == nothing | {"mailboxes": 1}
    assert owner.get(f"{API}/oauth/providers").json() == []
    with api.sessions() as db:
        entries = [
            (e.action, e.details)
            for e in db.scalars(
                select(AuditLog)
                .where(AuditLog.action.like("platform.oauth_client%"))
                .order_by(AuditLog.created_at)
            )
        ]
    client = {"provider": "google", "client_id": NEW_CLIENT}
    updated = client | {"previous_client_id": None, "new_secret": True}
    assert entries == [
        ("platform.oauth_client_updated", updated),
        (
            "platform.oauth_client_updated",
            updated | {"previous_client_id": NEW_CLIENT, "new_secret": False},
        ),
        ("platform.oauth_client_removed", client),
    ]


@pytest.mark.integration
def test_a_new_client_replaces_the_environment_s_and_mailboxes_reconnect(
    api: ApiHarness, google: FakeGoogle
) -> None:
    admin = _platform_admin(api)
    current = admin.get(PLATFORM_URL).json()
    assert (current["saved"], current["environment_client"], current["client_id"]) == (
        False,
        True,
        "client-1",
    )
    owner = api.signup("owner@acme.example", "Acme")
    assert _sign_in(owner, google)[0] == "connected"  # with the environment's client
    (mailbox,) = owner.get(f"{API}/accounts").json()

    google.clients[NEW_CLIENT] = "GOCSPX-new"
    body = {"client_id": NEW_CLIENT, "client_secret": "GOCSPX-new"}
    assert admin.put(PLATFORM_URL, json=body).status_code == 200
    with api.sessions() as db:
        account = db.get(InboxAccount, uuid.UUID(mailbox["id"]))
        assert account is not None
        with pytest.raises(oauth.OAuthGrantError, match="Unauthorized"):
            oauth.access_token(account)  # Google ties its sign-in to the old client

    assert _sign_in(owner, google, account_id=mailbox["id"])[0] == "reconnected"
    with api.sessions() as db:
        account = db.get(InboxAccount, uuid.UUID(mailbox["id"]))
        assert account is not None
        assert oauth.access_token(account) == "access-1"
