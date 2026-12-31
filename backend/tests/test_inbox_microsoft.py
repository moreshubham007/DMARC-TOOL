"""Microsoft 365 mailboxes: signing in (OAuth with PKCE), a token per service (IMAP, Graph),
refresh tokens replaced on every use, IMAP with XOAUTH2 and replies through Microsoft Graph.
Microsoft is faked with httpx.MockTransport."""

import base64
import imaplib
import uuid
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select, update

from app.core import crypto
from app.database.models import InboxAccount
from app.database.models.enums import InboxAccountStatus, InboxProvider
from app.inbox import imap_client, oauth, send, sync
from app.inbox.smtp import SmtpAuthError, SmtpError, SmtpRefusedError
from app.services import sign_in_clients
from tests.conftest import ApiHarness
from tests.helpers import make_settings
from tests.test_inbox_google import _mail, _platform_admin, _s256

API = "/api/v1/inbox"
GRAPH = urlsplit(oauth.GRAPH_API).path


class FakeMicrosoft:
    """Microsoft's token endpoint, which gives a token for one service at a time and a new
    refresh token every time, and the parts of Microsoft Graph we use."""

    def __init__(self) -> None:
        self.profile: dict[str, str | None] = {
            "mail": "Sales@Contoso.com",
            "userPrincipalName": "sales@contoso.onmicrosoft.com",
        }
        self.clients = {"ms-client": "ms-secret"}  # registered apps: client ID -> secret
        self.codes: dict[str, str] = {}  # code -> the PKCE challenge it was issued for
        self.issued = 0  # tokens handed out
        self.imap_allowed = True
        self.refresh_error: str | None = None
        self.send_status = [202]  # the answers to sending, in turn
        self.sent: list[tuple[str, bytes]] = []
        self.down = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("connection refused", request=request)
        if str(request.url) == oauth.MICROSOFT.token_url:
            return self._token({k: v[0] for k, v in parse_qs(request.content.decode()).items()})
        assert request.headers["Authorization"].startswith("Bearer graph-")  # never IMAP's
        if request.url.path == GRAPH:
            assert request.url.params["$select"] == "mail,userPrincipalName"
            return httpx.Response(200, json=self.profile)
        assert request.url.path == f"{GRAPH}/sendMail"
        self.sent.append((request.headers["Content-Type"], base64.b64decode(request.content)))
        status = self.send_status.pop(0)
        if status == 202:
            return httpx.Response(202)
        message = "At least one recipient is not valid."
        return httpx.Response(status, json={"error": {"code": "Error", "message": message}})

    def _token(self, form: dict[str, str]) -> httpx.Response:
        refused = {
            "error": "invalid_grant",
            "error_description": "AADSTS70000: The grant is expired.\r\nTrace ID: 1\r\n",
        }
        if form["client_id"] not in self.clients:  # as Microsoft answered at /organizations
            blocked = "AADSTS53003: Access has been blocked by Conditional Access policies."
            return httpx.Response(400, json=refused | {"error_description": blocked})
        if self.clients[form["client_id"]] != form["client_secret"]:
            wrong = "AADSTS7000215: Invalid client secret provided."
            return httpx.Response(401, json={"error": "invalid_client", "error_description": wrong})
        if form["grant_type"] == "client_credentials":  # a token of the app's own
            assert form["scope"] == "https://graph.microsoft.com/.default"
            return httpx.Response(400, json={"error": "invalid_request"})  # no tenant named
        if form["grant_type"] == "authorization_code":
            assert form["redirect_uri"] == oauth.redirect_uri(oauth.MICROSOFT)
            assert form["scope"] == oauth.MICROSOFT.api_scope  # one service per token
            if self.codes.get(form["code"]) != _s256(form["code_verifier"]):
                return httpx.Response(400, json=refused)
            return self._tokens(form["scope"])
        assert form["grant_type"] == "refresh_token"
        assert form["refresh_token"].startswith("refresh-")
        assert form["scope"] in (oauth.MICROSOFT.imap_scope, oauth.MICROSOFT.api_scope)
        if self.refresh_error:
            return httpx.Response(400, json=refused | {"error": self.refresh_error})
        if "IMAP" in form["scope"] and not self.imap_allowed:
            consent = "AADSTS65001: The user or administrator has not consented."
            return httpx.Response(400, json=refused | {"error_description": consent})
        return self._tokens(form["scope"])

    def _tokens(self, scope: str) -> httpx.Response:
        self.issued += 1
        service = "imap" if "IMAP" in scope else "graph"
        return httpx.Response(
            200,
            json={
                "token_type": "Bearer",
                "scope": scope,
                "expires_in": 4000,
                "access_token": f"{service}-{self.issued}",
                "refresh_token": f"refresh-{self.issued}",
            },
        )


@pytest.fixture
def microsoft(monkeypatch: pytest.MonkeyPatch) -> FakeMicrosoft:
    settings = make_settings(
        mailbox_encryption_keys=SecretStr(Fernet.generate_key().decode()),
        microsoft_oauth_client_id="ms-client",
        microsoft_oauth_client_secret=SecretStr("ms-secret"),
        google_oauth_client_id="",  # whatever .env says
    )
    monkeypatch.setattr(crypto, "get_settings", lambda: settings)
    monkeypatch.setattr(oauth, "get_settings", lambda: settings)
    monkeypatch.setattr(sign_in_clients, "get_settings", lambda: settings)
    fake = FakeMicrosoft()
    monkeypatch.setattr(oauth, "transport", httpx.MockTransport(fake.handler))
    monkeypatch.setattr(oauth, "_tokens", {})
    return fake


def _sign_in(
    client: TestClient, microsoft: FakeMicrosoft, **body: str
) -> tuple[str, dict[str, str]]:
    """Start, sign in at (fake) Microsoft, and come back: the outcome the Mailboxes page is
    told, and the sign-in page's parameters."""
    resp = client.post(f"{API}/oauth/microsoft/start", json=body)
    assert resp.status_code == 200, resp.text
    url = urlsplit(resp.json()["url"])
    assert url._replace(query="").geturl() == oauth.MICROSOFT.authorize_url
    params = {k: v[0] for k, v in parse_qs(url.query).items()}
    code = f"code-{len(microsoft.codes)}"
    microsoft.codes[code] = params["code_challenge"]
    back = client.get(
        f"{API}/oauth/microsoft/callback",
        params={"code": code, "state": params["state"]},
        follow_redirects=False,
    )
    assert back.status_code == 303, back.text
    return back.headers["location"].removeprefix("/mailbox-sign-in?oauth="), params


@pytest.mark.integration
def test_signing_in_with_microsoft_connects_the_mailbox(
    api: ApiHarness, microsoft: FakeMicrosoft
) -> None:
    owner = api.signup("owner@acme.example", "Acme")
    assert owner.get(f"{API}/oauth/providers").json() == ["microsoft"]

    outcome, params = _sign_in(owner, microsoft)
    assert outcome == "connected"
    assert {k: v for k, v in params.items() if k not in ("state", "code_challenge")} == {
        "client_id": "ms-client",
        "redirect_uri": oauth.redirect_uri(oauth.MICROSOFT),
        "response_type": "code",
        "scope": "offline_access https://outlook.office.com/IMAP.AccessAsUser.All "
        "https://graph.microsoft.com/Mail.Send https://graph.microsoft.com/User.Read",
        "prompt": "select_account",
        "code_challenge_method": "S256",
    }
    (mailbox,) = owner.get(f"{API}/accounts").json()
    assert (mailbox["provider"], mailbox["email_address"]) == ("microsoft", "sales@contoso.com")
    assert (mailbox["imap_host"], mailbox["imap_port"], mailbox["smtp_host"]) == (
        "outlook.office365.com",
        993,
        None,
    )
    with api.sessions() as db:
        account = db.get(InboxAccount, uuid.UUID(mailbox["id"]))
        assert account is not None
        # The newest refresh token: from checking that IMAP's token is given too.
        assert crypto.decrypt(account.credentials_encrypted) == "refresh-2"
    assert _sign_in(owner, microsoft)[0] == "exists"

    # An admin who approved only part of it: no token for IMAP, so nothing is saved.
    microsoft.profile = {"mail": None, "userPrincipalName": "Ops@Contoso.com"}
    microsoft.imap_allowed = False
    assert _sign_in(owner, microsoft)[0] == "scope"
    microsoft.imap_allowed = True
    assert _sign_in(owner, microsoft)[0] == "connected"  # without a mail address: the sign-in
    listed = sorted(m["email_address"] for m in owner.get(f"{API}/accounts").json())
    assert listed == ["ops@contoso.com", "sales@contoso.com"]


@pytest.mark.integration
def test_each_service_has_its_own_token_and_the_newest_refresh_token_is_kept(
    api: ApiHarness, microsoft: FakeMicrosoft
) -> None:
    owner = api.signup("owner@acme.example", "Acme")
    assert _sign_in(owner, microsoft)[0] == "connected"  # tokens 1 (Graph) and 2 (IMAP)

    with api.sessions() as db:
        account = db.scalars(select(InboxAccount)).one()
        assert oauth.access_token(account) == "imap-3"
        assert crypto.decrypt(account.credentials_encrypted) == "refresh-3"
        assert oauth.access_token(account) == "imap-3"  # from memory
        assert oauth.access_token(account, api=True) == "graph-4"
    with api.sessions() as db:
        stored = db.scalars(select(InboxAccount.credentials_encrypted)).one()
        assert crypto.decrypt(stored) == "refresh-4"

    with api.sessions() as db:
        account = db.scalars(select(InboxAccount)).one()
        with api.sessions() as other:  # reconnected meanwhile
            other.execute(update(InboxAccount).values(credentials_encrypted=crypto.encrypt("new")))
            other.commit()
        assert oauth.access_token(account, fresh=True) == "imap-5"
    with api.sessions() as db:
        stored = db.scalars(select(InboxAccount.credentials_encrypted)).one()
        assert crypto.decrypt(stored) == "new"  # not replaced by the older sign-in's token


@pytest.mark.integration
def test_a_mailbox_microsoft_refuses_over_imap_is_marked_failed(
    api: ApiHarness, microsoft: FakeMicrosoft, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Conn:
        def __init__(self) -> None:
            self.answers: list[object] = []

        def authenticate(self, mechanism: str, answer: Any) -> tuple[str, list[bytes]]:
            self.answers = [mechanism, answer(b"")]
            raise imaplib.IMAP4.error("AUTHENTICATE failed.")

        def logout(self) -> None:
            pass

    conn = Conn()
    monkeypatch.setattr(imap_client, "_PinnedIMAP4_SSL", lambda *args: conn)
    monkeypatch.setattr(imap_client, "public_addresses", lambda host, *_: (host, ["192.0.2.10"]))
    owner = api.signup("owner@acme.example", "Acme")
    assert _sign_in(owner, microsoft)[0] == "connected"
    with api.sessions() as db:
        account_id = db.scalars(select(InboxAccount.id)).one()

    sync.sync_account(api.sessions, account_id, imap_client.open_mailbox, history_days=90)
    assert conn.answers == ["XOAUTH2", b"user=sales@contoso.com\x01auth=Bearer imap-3\x01\x01"]
    with api.sessions() as db:
        account = db.scalars(select(InboxAccount)).one()
        # Marked at once, although signing in replaced the refresh token on the way.
        assert account.status == InboxAccountStatus.AUTH_FAILED
        assert crypto.decrypt(account.credentials_encrypted) == "refresh-3"
        assert account.last_error is not None
        assert account.last_error.startswith("outlook.office365.com refused the sign-in")
        assert "ask your Microsoft 365 admin to turn on IMAP" in account.last_error


def test_mail_from_microsoft_mailboxes_goes_through_graph(microsoft: FakeMicrosoft) -> None:
    account = InboxAccount(
        id=uuid.uuid4(),
        provider=InboxProvider.MICROSOFT,
        email_address="sales@contoso.com",
        imap_host="outlook.office365.com",
        imap_port=993,
        username="sales@contoso.com",
        credentials_encrypted=crypto.encrypt("refresh-0"),
    )
    raw = b"From: sales@contoso.com\r\nTo: ann@client.example\r\nSubject: Re: Hi\r\n\r\nThanks\r\n"
    assert send.send(account, _mail(raw)) == []
    assert microsoft.sent == [("text/plain", raw)]

    microsoft.send_status = [401, 202]  # the token ended early: again with a new one
    assert send.send(account, _mail(raw)) == []
    assert microsoft.issued == 2

    for status, error, text in (
        ([400], SmtpRefusedError, r"Microsoft refused the message \(At least one recipient"),
        ([429], SmtpError, "Microsoft didn't take the message"),
        ([401, 401], SmtpAuthError, "Microsoft refused the mailbox's sign-in"),
    ):
        microsoft.send_status = status
        with pytest.raises(error, match=text):
            send.send(account, _mail(raw))
    microsoft.down = True
    with pytest.raises(SmtpError, match="Couldn't reach Microsoft"):
        send.send(account, _mail(raw))
    microsoft.down, microsoft.refresh_error = False, "invalid_grant"
    account.credentials_encrypted = crypto.encrypt("refresh-revoked")
    with pytest.raises(
        SmtpAuthError, match=r"accepts this sign-in \(AADSTS70000: The grant is expired\)"
    ):
        send.send(account, _mail(raw))


# ------------------------------------------------------------ Platform → Settings → Microsoft Entra

PLATFORM_URL = "/api/v1/platform/sign-in/microsoft"
NEW_APP = "0f8fad5b-d9cb-469f-a165-70867728950e"


@pytest.mark.integration
def test_a_platform_admin_sets_up_microsoft_sign_in_without_the_environment(
    api: ApiHarness, microsoft: FakeMicrosoft, monkeypatch: pytest.MonkeyPatch
) -> None:
    unset = make_settings(google_oauth_client_id="", microsoft_oauth_client_id="")
    monkeypatch.setattr(oauth, "get_settings", lambda: unset)
    monkeypatch.setattr(sign_in_clients, "get_settings", lambda: unset)
    admin = _platform_admin(api)
    owner = api.signup("owner@contoso.example", "Contoso")
    assert owner.get(PLATFORM_URL).status_code == 403
    off = admin.get(PLATFORM_URL).json()
    assert (off["saved"], off["environment_client"], off["client_id"]) == (False, False, None)
    assert off["redirect_uri"] == oauth.redirect_uri(oauth.MICROSOFT)
    no_client = {"client_id": None, "admin_consent_url": None}
    assert owner.get(f"{API}/oauth/microsoft/client").json() == no_client

    microsoft.clients[NEW_APP] = "ms-new"  # registered in Microsoft Entra
    body = {"client_id": NEW_APP, "client_secret": "ms-new"}
    for wrong, why in (
        ({"client_id": "inbox-fairy"}, "isn't an application (client) ID"),
        ({"client_secret": "the-secret-id"}, "Paste the secret's Value, not its Secret ID"),
    ):
        refused = admin.put(PLATFORM_URL, json=body | wrong)
        assert refused.status_code == 400 and why in refused.json()["detail"], refused.text
    saved = admin.put(PLATFORM_URL, json=body)
    assert saved.status_code == 200, saved.text
    assert (saved.json()["saved"], saved.json()["client_id"]) == (True, NEW_APP)
    assert "ms-new" not in saved.text

    # Customers sign in with it, and get the link their Microsoft 365 admin approves it with.
    assert owner.get(f"{API}/oauth/providers").json() == ["microsoft"]
    client = owner.get(f"{API}/oauth/microsoft/client").json()
    assert client["client_id"] == NEW_APP
    consent = urlsplit(client["admin_consent_url"])
    assert consent._replace(query="").geturl() == (
        "https://login.microsoftonline.com/organizations/v2.0/adminconsent"
    )
    assert parse_qs(consent.query) == {
        "client_id": [NEW_APP],
        "scope": [oauth.MICROSOFT.scope],
        "redirect_uri": [oauth.redirect_uri(oauth.MICROSOFT)],
        "state": [oauth.ADMIN_CONSENT_STATE],
    }
    outcome, params = _sign_in(owner, microsoft)
    assert (outcome, params["client_id"]) == ("connected", NEW_APP)
    assert admin.get(PLATFORM_URL).json()["mailboxes"] == 1

    removed = admin.delete(PLATFORM_URL)
    assert removed.status_code == 200 and removed.json()["client_id"] is None
    assert owner.get(f"{API}/oauth/providers").json() == []


@pytest.mark.integration
def test_a_microsoft_365_admin_approving_inbox_fairy_needs_no_account(api: ApiHarness) -> None:
    callback = f"{API}/oauth/microsoft/callback"
    anyone = api.client()
    for params, outcome in (
        ({"admin_consent": "True", "tenant": str(uuid.uuid4())}, "granted"),
        ({"error": "access_denied", "error_description": "AADSTS65004: Declined."}, "declined"),
        ({"error": "invalid_request", "error_description": "AADSTS90094"}, "failed"),
    ):
        back = anyone.get(
            callback, params=params | {"state": "admin-consent"}, follow_redirects=False
        )
        assert back.status_code == 303, back.text
        assert back.headers["location"] == f"/admin-consent?outcome={outcome}"
    # Coming back from signing in to a mailbox still needs the member who started it.
    assert anyone.get(callback, params={"code": "c", "state": "s"}).status_code == 401
