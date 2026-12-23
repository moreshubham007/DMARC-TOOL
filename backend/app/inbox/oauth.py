"""Google sign-in for connected mailboxes (Microsoft follows in the same shape).

The authorization code flow with PKCE (RFC 7636):
1. authorize_url(): the browser goes to Google with a `state` encrypted with the mailbox
   keys. It names the member, organization and mailbox the sign-in is for, holds the PKCE
   verifier and expires after STATE_TTL_SECONDS, so nothing is stored in between.
2. Google sends the browser back to our callback with a code. exchange() trades it, with
   the verifier, for tokens, and asks Gmail which address signed in.

The refresh token is stored encrypted on the mailbox and never changes. Access tokens last
an hour: each process keeps the ones it got in memory until shortly before they expire, so
the database is never written while a mailbox syncs.
"""

import base64
import hashlib
import json
import secrets
import time
import uuid
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx

from app.core import crypto
from app.core.config import get_settings
from app.database.models import InboxAccount
from app.database.models.enums import InboxProvider

TIMEOUT_SECONDS = 15.0
STATE_TTL_SECONDS = 600
REFRESH_EARLY_SECONDS = 300  # a token that expires sooner than this is replaced first
GMAIL_API = "https://gmail.googleapis.com/gmail/v1/users/me"
# Tests put an httpx.MockTransport here.
transport: httpx.BaseTransport | None = None


@dataclass(frozen=True)
class Provider:
    name: InboxProvider
    label: str
    authorize_url: str
    token_url: str
    scope: str
    imap_host: str


GOOGLE = Provider(
    name=InboxProvider.GOOGLE,
    label="Google",
    authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
    token_url="https://oauth2.googleapis.com/token",  # noqa: S106  # a URL, not a password
    scope="https://mail.google.com/",  # the only Gmail scope that allows IMAP
    imap_host="imap.gmail.com",
)
PROVIDERS = {GOOGLE.name: GOOGLE}


class OAuthError(Exception):
    """Signing in with the provider failed. The message is safe to show."""


class OAuthGrantError(OAuthError):
    """The provider refused the code or the saved sign-in: used, expired or revoked."""


class OAuthScopeError(OAuthError):
    """The member signed in but didn't allow access to their mail."""


def http() -> httpx.Client:
    return httpx.Client(timeout=TIMEOUT_SECONDS, transport=transport)


def _client(provider: Provider) -> tuple[str, str]:
    settings = get_settings()
    client_id = settings.google_oauth_client_id
    secret = settings.google_oauth_client_secret.get_secret_value()
    if not (client_id and secret):
        raise OAuthError(f"{provider.label} sign-in is not set up on this server.")
    return client_id, secret


def configured(provider: Provider) -> bool:
    try:
        _client(provider)
    except OAuthError:
        return False
    return True


def redirect_uri(provider: Provider) -> str:
    base = get_settings().frontend_base_url.rstrip("/")
    return f"{base}/api/v1/inbox/oauth/{provider.name.value}/callback"


# --------------------------------------------------------------------------- sign-in


@dataclass(frozen=True)
class State:
    provider: InboxProvider
    user_id: uuid.UUID
    organization_id: uuid.UUID
    account_id: uuid.UUID | None  # the mailbox being reconnected, if any
    verifier: str  # PKCE


def new_state(
    provider: Provider,
    user_id: uuid.UUID,
    organization_id: uuid.UUID,
    account_id: uuid.UUID | None,
) -> State:
    return State(provider.name, user_id, organization_id, account_id, secrets.token_urlsafe(48))


def encode_state(state: State) -> str:
    data = {
        "p": state.provider.value,
        "u": str(state.user_id),
        "o": str(state.organization_id),
        "a": str(state.account_id) if state.account_id else None,
        "v": state.verifier,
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
        )
    except (crypto.DecryptionError, ValueError, KeyError, TypeError) as exc:
        raise OAuthGrantError("The sign-in expired or was started elsewhere.") from exc


def authorize_url(provider: Provider, state: State, *, login_hint: str | None = None) -> str:
    """The provider's sign-in page, which sends the browser back to redirect_uri()."""
    challenge = base64.urlsafe_b64encode(hashlib.sha256(state.verifier.encode()).digest())
    params = {
        "client_id": _client(provider)[0],
        "redirect_uri": redirect_uri(provider),
        "response_type": "code",
        "scope": provider.scope,
        "access_type": "offline",  # a refresh token: the mailbox syncs while nobody is here
        "prompt": "consent",  # Google only sends a refresh token when it asked for consent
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


def exchange(provider: Provider, code: str, verifier: str) -> Grant:
    """Trade the code from the callback for tokens, and find which address signed in."""
    data = _token(
        provider,
        {
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": redirect_uri(provider),
        },
    )
    # Google lets people untick the mail box on its consent screen.
    if provider.scope not in str(data.get("scope", "")).split():
        raise OAuthScopeError("Access to the mail was not allowed.")
    refresh_token = data.get("refresh_token")
    if not isinstance(refresh_token, str) or not refresh_token:
        raise OAuthError(f"{provider.label} sent no refresh token.")
    access_token, _ = _access(data)
    return Grant(_gmail_address(access_token), refresh_token)


def _gmail_address(access_token: str) -> str:
    try:
        with http() as client:
            resp = client.get(
                f"{GMAIL_API}/profile", headers={"Authorization": f"Bearer {access_token}"}
            )
        address = resp.json().get("emailAddress") if resp.status_code == 200 else None
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        raise OAuthError(f"Couldn't ask Gmail which address signed in: {exc}") from exc
    if not isinstance(address, str) or "@" not in address:
        raise OAuthError(f"Gmail didn't say which address signed in ({google_error(resp)}).")
    return address.strip().lower()


# --------------------------------------------------------------------------- tokens


def _token(provider: Provider, form: dict[str, str]) -> dict[str, Any]:
    client_id, secret = _client(provider)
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
    if error == "invalid_grant":
        why = str(data.get("error_description") or error).rstrip(".")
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


# account id -> (the saved sign-in it came from, access token, when it expires)
_tokens: dict[uuid.UUID, tuple[bytes, str, float]] = {}


def access_token(account: InboxAccount, *, fresh: bool = False) -> str:
    """A current access token for a Google mailbox, from memory or from its refresh token.

    Raises OAuthGrantError when Google no longer accepts the saved sign-in, DecryptionError
    when it can't be read, OAuthError for anything else.
    """
    cached = _tokens.get(account.id)
    if (
        not fresh
        and cached is not None
        and cached[0] == account.credentials_encrypted  # not reconnected since
        and cached[2] - REFRESH_EARLY_SECONDS > time.time()
    ):
        return cached[1]
    refresh_token = crypto.decrypt(account.credentials_encrypted)
    data = _token(
        PROVIDERS[account.provider], {"grant_type": "refresh_token", "refresh_token": refresh_token}
    )
    token, expires_at = _access(data)
    _tokens[account.id] = (account.credentials_encrypted, token, expires_at)
    return token


def google_error(resp: httpx.Response) -> str:
    """Google APIs' own words for an error answer, or its status code."""
    try:
        message = resp.json()["error"]["message"]
    except (ValueError, KeyError, TypeError):
        return f"HTTP {resp.status_code}"
    return str(message)[:200].rstrip(".")
