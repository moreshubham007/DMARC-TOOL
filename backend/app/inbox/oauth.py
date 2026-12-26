"""Google and Microsoft sign-in for connected mailboxes.

The authorization code flow with PKCE (RFC 7636):
1. authorize_url(): the browser goes to the provider with a `state` encrypted with the
   mailbox keys. It names the member, organization and mailbox the sign-in is for, holds the
   PKCE verifier and expires after STATE_TTL_SECONDS, so nothing is stored in between.
2. The provider sends the browser back to our callback with a code. exchange() trades it,
   with the verifier, for tokens, and asks the provider which address signed in.

The refresh token is stored encrypted on the mailbox. Google's never changes. Microsoft sends
a new one with every access token: it replaces the stored one, unless the mailbox was
reconnected meanwhile. Access tokens last about an hour: each process keeps the ones it got
in memory until shortly before they expire.

Google's one access token serves both IMAP and the Gmail API. Microsoft gives a token for one
service at a time: one for its IMAP server, another for Microsoft Graph, which sends replies.

Each provider's OAuth client is the one a platform admin saved (Platform → Settings → Google
APIs or Microsoft Entra), else GOOGLE_OAUTH_* or MICROSOFT_OAUTH_* from the environment.
"""

import base64
import hashlib
import json
import logging
import secrets
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

import httpx
from sqlalchemy import select, update
from sqlalchemy.orm import Session, object_session
from sqlalchemy.orm.attributes import set_committed_value

from app.core import crypto
from app.core.config import get_settings
from app.database.models import InboxAccount, PlatformOAuthClient
from app.database.models.enums import InboxProvider

logger = logging.getLogger(__name__)
TIMEOUT_SECONDS = 15.0
STATE_TTL_SECONDS = 600
REFRESH_EARLY_SECONDS = 300  # a token that expires sooner than this is replaced first
GMAIL_API = "https://gmail.googleapis.com/gmail/v1/users/me"
GRAPH_API = "https://graph.microsoft.com/v1.0/me"
# Tests put an httpx.MockTransport here.
transport: httpx.BaseTransport | None = None


@dataclass(frozen=True)
class Provider:
    name: InboxProvider
    label: str
    authorize_url: str
    token_url: str
    scope: str  # everything asked for at sign-in
    authorize_params: dict[str, str]
    profile_url: str  # says who signed in
    profile_fields: tuple[str, ...]  # the first one set is the mailbox's address
    imap_host: str
    # Microsoft: what its token for IMAP, and its token for Graph, are asked for with.
    imap_scope: str | None = None
    api_scope: str | None = None


GOOGLE = Provider(
    name=InboxProvider.GOOGLE,
    label="Google",
    authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
    token_url="https://oauth2.googleapis.com/token",  # noqa: S106  # a URL, not a password
    scope="https://mail.google.com/",  # the only Gmail scope that allows IMAP
    authorize_params={
        "access_type": "offline",  # a refresh token: the mailbox syncs while nobody is here
        # Google only sends a refresh token when it asked for consent. Choosing the account
        # lets a second mailbox be connected from a browser signed in to the first.
        "prompt": "consent select_account",
    },
    profile_url=f"{GMAIL_API}/profile",
    profile_fields=("emailAddress",),
    imap_host="imap.gmail.com",
)

# Work and school accounts only: for personal Outlook.com accounts Microsoft's IMAP sign-in
# and sending through Graph are unreliable.
_LOGIN = "https://login.microsoftonline.com/organizations"
_ENTRA = f"{_LOGIN}/oauth2/v2.0"
_IMAP = "https://outlook.office.com/IMAP.AccessAsUser.All"
_GRAPH = "https://graph.microsoft.com/Mail.Send https://graph.microsoft.com/User.Read"
MICROSOFT = Provider(
    name=InboxProvider.MICROSOFT,
    label="Microsoft",
    authorize_url=f"{_ENTRA}/authorize",
    token_url=f"{_ENTRA}/token",
    scope=f"offline_access {_IMAP} {_GRAPH}",
    authorize_params={"prompt": "select_account"},  # so a second mailbox can be connected
    profile_url=f"{GRAPH_API}?$select=mail,userPrincipalName",
    profile_fields=("mail", "userPrincipalName"),
    imap_host="outlook.office365.com",
    imap_scope=f"offline_access {_IMAP}",
    api_scope=f"offline_access {_GRAPH}",
)
PROVIDERS = {p.name: p for p in (GOOGLE, MICROSOFT)}


class OAuthError(Exception):
    """Signing in with the provider failed. The message is safe to show."""


class OAuthGrantError(OAuthError):
    """The provider refused the code or the saved sign-in: used, expired or revoked."""


class OAuthScopeError(OAuthError):
    """The member signed in but didn't allow access to their mail."""


def http() -> httpx.Client:
    return httpx.Client(timeout=TIMEOUT_SECONDS, transport=transport)


def environment_client(provider: Provider) -> tuple[str, str] | None:
    """The OAuth client id and secret in GOOGLE_OAUTH_* or MICROSOFT_OAUTH_*, if both are set."""
    settings = get_settings()
    client_id, secret = {
        InboxProvider.GOOGLE: (
            settings.google_oauth_client_id,
            settings.google_oauth_client_secret,
        ),
        InboxProvider.MICROSOFT: (
            settings.microsoft_oauth_client_id,
            settings.microsoft_oauth_client_secret,
        ),
    }[provider.name]
    if not (client_id and secret.get_secret_value()):
        return None
    return client_id, secret.get_secret_value()


def _client(provider: Provider, db: Session | None) -> tuple[str, str]:
    """The OAuth client's id and secret. Without `db` (a mailbox not loaded from the
    database), the environment's."""
    if db is not None:
        saved = db.scalar(
            select(PlatformOAuthClient).where(PlatformOAuthClient.provider == provider.name)
        )
        if saved is not None:
            try:
                return saved.client_id, crypto.decrypt(saved.client_secret_encrypted)
            except crypto.DecryptionError as exc:
                logger.warning(
                    "Cannot decrypt the saved %s client secret: save it again", provider.label
                )
                raise OAuthError(f"{provider.label} sign-in is not set up on this server.") from exc
    client = environment_client(provider)
    if client is None:
        raise OAuthError(f"{provider.label} sign-in is not set up on this server.")
    return client


def client_id(db: Session, provider: Provider) -> str | None:
    """The OAuth client's id, None while sign-in isn't set up. Not a secret: the provider's
    sign-in page shows it."""
    try:
        return _client(provider, db)[0]
    except OAuthError:
        return None


def configured(db: Session, provider: Provider) -> bool:
    return client_id(db, provider) is not None


def redirect_uri(provider: Provider) -> str:
    base = get_settings().frontend_base_url.rstrip("/")
    return f"{base}/api/v1/inbox/oauth/{provider.name.value}/callback"


ADMIN_CONSENT_STATE = "admin-consent"  # tells the callback a Microsoft 365 admin is back


def admin_consent_url(db: Session) -> str | None:
    """Microsoft's page where a Microsoft 365 admin approves Inbox Fairy for everyone in
    their organization, as organizations that don't let people approve apps themselves
    need. It comes back to the callback with ADMIN_CONSENT_STATE. None while Microsoft
    sign-in is off."""
    client = client_id(db, MICROSOFT)
    if client is None:
        return None
    params = {
        "client_id": client,
        "scope": MICROSOFT.scope,
        "redirect_uri": redirect_uri(MICROSOFT),
        "state": ADMIN_CONSENT_STATE,
    }
    return f"{_LOGIN}/v2.0/adminconsent?{urlencode(params)}"


# --------------------------------------------------------------------------- sign-in


@dataclass(frozen=True)
class State:
    provider: InboxProvider
    user_id: uuid.UUID
    organization_id: uuid.UUID
    account_id: uuid.UUID | None  # the mailbox being reconnected, if any
    verifier: str  # PKCE
    sync_from: datetime | None = None  # a new mailbox's start, chosen before signing in


def new_state(
    provider: Provider,
    user_id: uuid.UUID,
    organization_id: uuid.UUID,
    account_id: uuid.UUID | None,
    sync_from: datetime | None = None,
) -> State:
    return State(
        provider.name, user_id, organization_id, account_id, secrets.token_urlsafe(48), sync_from
    )


def encode_state(state: State) -> str:
    data = {
        "p": state.provider.value,
        "u": str(state.user_id),
        "o": str(state.organization_id),
        "a": str(state.account_id) if state.account_id else None,
        "v": state.verifier,
        "f": state.sync_from.isoformat() if state.sync_from else None,
    }
    return crypto.encrypt(json.dumps(data)).decode("ascii")


def decode_state(value: str) -> State:
    """Raises OAuthGrantError when the state was changed, made elsewhere or is too old."""
    try:
        data = json.loads(crypto.decrypt(value.encode("ascii"), ttl=STATE_TTL_SECONDS))
        return State(
            InboxProvider(data["p"]),
            uuid.UUID(data["u"]),
            uuid.UUID(data["o"]),
            uuid.UUID(data["a"]) if data["a"] else None,
            str(data["v"]),
            datetime.fromisoformat(data["f"]) if data.get("f") else None,
        )
    except (crypto.DecryptionError, ValueError, KeyError, TypeError) as exc:
        raise OAuthGrantError("The sign-in expired or was started elsewhere.") from exc


def authorize_url(
    db: Session, provider: Provider, state: State, *, login_hint: str | None = None
) -> str:
    """The provider's sign-in page, which sends the browser back to redirect_uri()."""
    challenge = base64.urlsafe_b64encode(hashlib.sha256(state.verifier.encode()).digest())
    params = {
        "client_id": _client(provider, db)[0],
        "redirect_uri": redirect_uri(provider),
        "response_type": "code",
        "scope": provider.scope,
        **provider.authorize_params,
        "state": encode_state(state),
        "code_challenge": challenge.rstrip(b"=").decode("ascii"),
        "code_challenge_method": "S256",
    }
    if login_hint:
        params["login_hint"] = login_hint
    return f"{provider.authorize_url}?{urlencode(params)}"


@dataclass(frozen=True)
class Grant:
    email_address: str
    refresh_token: str


def exchange(db: Session, provider: Provider, code: str, verifier: str) -> Grant:
    """Trade the code from the callback for tokens, and find which address signed in."""
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "code_verifier": verifier,
        "redirect_uri": redirect_uri(provider),
    }
    if provider.api_scope:
        form["scope"] = provider.api_scope  # Microsoft: Graph's token, which says who it is
    data = _token(provider, form, db)
    # Google lets people untick the mail box on its consent screen.
    granted = str(data.get("scope", "")).split()
    if provider.name == InboxProvider.GOOGLE and provider.scope not in granted:
        raise OAuthScopeError("Access to the mail was not allowed.")
    refresh_token = _refresh_token(data)
    if refresh_token is None:
        raise OAuthError(f"{provider.label} sent no refresh token.")
    address = _address(provider, _access(data)[0])
    if provider.imap_scope:  # Microsoft: check that its IMAP server's token is given too
        try:
            data = _token(
                provider,
                {
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                    "scope": provider.imap_scope,
                },
                db,
            )
        except OAuthGrantError as exc:
            raise OAuthScopeError("Access to the mail over IMAP was not allowed.") from exc
        _access(data)
        refresh_token = _refresh_token(data) or refresh_token
    return Grant(address, refresh_token)


def _address(provider: Provider, access_token: str) -> str:
    try:
        with http() as client:
            resp = client.get(
                provider.profile_url, headers={"Authorization": f"Bearer {access_token}"}
            )
        profile = resp.json() if resp.status_code == 200 else {}
        address = next((profile[f] for f in provider.profile_fields if profile.get(f)), None)
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        raise OAuthError(f"Couldn't ask {provider.label} which address signed in: {exc}") from exc
    if not isinstance(address, str) or "@" not in address:
        raise OAuthError(
            f"{provider.label} didn't say which address signed in ({api_error(resp)})."
        )
    return address.strip().lower()


# --------------------------------------------------------------------------- tokens


def _token(provider: Provider, form: dict[str, str], db: Session | None) -> dict[str, Any]:
    client_id, secret = _client(provider, db)
    try:
        with http() as client:
            resp = client.post(
                provider.token_url,
                data={**form, "client_id": client_id, "client_secret": secret},
            )
        data = resp.json()
    except httpx.HTTPError as exc:
        raise OAuthError(f"Couldn't reach {provider.label}: {exc}") from exc
    except ValueError as exc:
        raise OAuthError(f"{provider.label} answered {resp.status_code} without details.") from exc
    if resp.status_code == 200 and isinstance(data, dict):
        return data
    error = data.get("error") if isinstance(data, dict) else None
    # Google: unauthorized_client when the sign-in was made with another OAuth client, as
    # after a platform admin changed it. Signing in again with the new one fixes it.
    if error == "invalid_grant" or (provider is GOOGLE and error == "unauthorized_client"):
        # Microsoft adds trace and correlation ids on further lines.
        why = str(data.get("error_description") or error).splitlines()[0][:200].rstrip(".")
        raise OAuthGrantError(f"{provider.label} no longer accepts this sign-in ({why}).")
    raise OAuthError(f"{provider.label} refused the sign-in ({error or resp.status_code}).")


def _access(data: dict[str, Any]) -> tuple[str, float]:
    token = data.get("access_token")
    if not isinstance(token, str) or not token:
        raise OAuthError("The sign-in answer had no access token.")
    try:
        lifetime = float(data.get("expires_in", 3600))
    except (TypeError, ValueError):
        lifetime = 3600.0
    return token, time.time() + lifetime


def _refresh_token(data: dict[str, Any]) -> str | None:
    token = data.get("refresh_token")
    return token if isinstance(token, str) and token else None


# (account id, scope) -> (the saved sign-ins it was made from, access token, when it expires)
_tokens: dict[tuple[uuid.UUID, str | None], tuple[frozenset[bytes], str, float]] = {}


def access_token(account: InboxAccount, *, api: bool = False, fresh: bool = False) -> str:
    """A current access token for the mailbox's IMAP server, or with `api` for sending (the
    Gmail API, Microsoft Graph): from memory, or made with its refresh token.

    Raises OAuthGrantError when the provider no longer accepts the saved sign-in,
    DecryptionError when it can't be read, OAuthError for anything else.
    """
    provider = PROVIDERS[account.provider]
    scope = provider.api_scope if api else provider.imap_scope
    cached = _tokens.get((account.id, scope))
    if (
        not fresh
        and cached is not None
        and account.credentials_encrypted in cached[0]  # not reconnected since
        and cached[2] - REFRESH_EARLY_SECONDS > time.time()
    ):
        return cached[1]
    refresh_token = crypto.decrypt(account.credentials_encrypted)
    form = {"grant_type": "refresh_token", "refresh_token": refresh_token}
    if scope:
        form["scope"] = scope
    data = _token(provider, form, object_session(account))
    token, expires_at = _access(data)
    made_from = {account.credentials_encrypted}
    replaced = _refresh_token(data)
    if replaced and replaced != refresh_token:
        saved = _save_refresh_token(account, crypto.encrypt(replaced))
        if saved:
            made_from.add(saved)
    _tokens[(account.id, scope)] = (frozenset(made_from), token, expires_at)
    return token


def _save_refresh_token(account: InboxAccount, credentials: bytes) -> bytes | None:
    """Store the refresh token the provider replaced, in a transaction of its own, unless
    the mailbox was reconnected or removed meanwhile. Losing that race costs nothing: Microsoft
    doesn't revoke the old one when it hands out a new one."""
    session = object_session(account)
    if session is None:
        return None  # not loaded from the database
    # The engine, not the caller's connection: a sync run's session is pinned to the
    # connection holding its lock (one_run), and this must not join its transaction.
    with Session(session.get_bind().engine) as db, db.begin():
        saved = db.scalar(
            update(InboxAccount)
            .where(
                InboxAccount.id == account.id,
                InboxAccount.credentials_encrypted == account.credentials_encrypted,
            )
            .values(credentials_encrypted=credentials)
            .returning(InboxAccount.id)
        )
    if not saved:
        return None
    # The loaded mailbox shows it too, without its own session writing it again.
    set_committed_value(account, "credentials_encrypted", credentials)
    return credentials


_UNKNOWN_CLIENT = {
    InboxProvider.GOOGLE: (
        "Google doesn't know this client ID and secret. Copy both again from the OAuth "
        "client in Google Cloud."
    ),
    InboxProvider.MICROSOFT: (
        "Microsoft doesn't accept this client ID and secret. Paste the secret's Value, not "
        "its Secret ID, and check that it hasn't expired."
    ),
}


def check_client(provider: Provider, client_id: str, secret: str) -> None:
    """Whether the provider knows this OAuth client and its secret, without signing anyone
    in. Raises OAuthError, with a message safe to show.

    Google checks the client before the code, so a made-up code comes back invalid_grant
    only when both are right. Microsoft reads the code first, so it is asked for a token of
    the app's own instead: it answers invalid_client to a wrong or expired secret."""
    if provider is GOOGLE:
        form = {
            "grant_type": "authorization_code",
            "code": "made-up",
            "redirect_uri": redirect_uri(GOOGLE),
        }
    else:
        # shortcut: an unknown client ID passes, since Microsoft answers it like a blocked
        # request, and shows only at the first sign-in; check it another way if mistyped IDs
        # become a support problem. A known app's secret is checked.
        form = {"grant_type": "client_credentials", "scope": "https://graph.microsoft.com/.default"}
    try:
        with http() as client:
            resp = client.post(
                provider.token_url,
                data={**form, "client_id": client_id, "client_secret": secret},
            )
        error = resp.json().get("error")
    except httpx.HTTPError as exc:
        raise OAuthError(f"Couldn't reach {provider.label}: {exc}") from exc
    except (ValueError, AttributeError) as exc:
        raise OAuthError(f"{provider.label} answered {resp.status_code} without details.") from exc
    if error == "invalid_client":
        raise OAuthError(_UNKNOWN_CLIENT[provider.name])
    if provider is GOOGLE:
        known = error == "invalid_grant"
    else:
        known = resp.status_code < 500 and error != "unauthorized_client"
    if not known:
        raise OAuthError(
            f"{provider.label} refused this OAuth client ({error or resp.status_code})."
        )


def api_error(resp: httpx.Response) -> str:
    """Google's or Microsoft's own words for an error answer, or its status code."""
    try:
        message = resp.json()["error"]["message"]
    except (ValueError, KeyError, TypeError):
        return f"HTTP {resp.status_code}"
    return str(message)[:200].rstrip(".")
