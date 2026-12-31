"""Phase 2: registration, verification, sessions, CSRF, password reset, rate limits."""

import logging
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select, update

from app.core.config import get_settings
from app.database.models import (
    AuditLog,
    Organization,
    OrganizationMember,
    User,
    UserSession,
    UserToken,
)
from app.database.models.enums import MemberRole
from app.services import turnstile
from tests.conftest import PASSWORD, ApiHarness

pytestmark = pytest.mark.integration

API = "/api/v1"


def test_register_verify_login_flow(api: ApiHarness) -> None:
    client = api.client()
    resp = client.post(
        f"{API}/auth/register",
        json={"email": " Owner@Acme.Example ", "password": PASSWORD},
    )
    assert resp.status_code == 202

    with api.sessions() as db:
        user = db.scalars(select(User)).one()
        # Registration creates no organization: the user names one after verifying.
        assert db.scalar(select(func.count()).select_from(OrganizationMember)) == 0
        assert db.scalar(select(func.count()).select_from(Organization)) == 0
    assert user.email == "owner@acme.example"  # normalized
    assert user.password_hash.startswith("$argon2id$")
    assert PASSWORD not in user.password_hash
    assert user.email_verified_at is None

    login = client.post(
        f"{API}/auth/login", json={"email": "owner@acme.example", "password": PASSWORD}
    )
    assert login.status_code == 200
    cookies = login.headers.get_list("set-cookie")
    session_cookie = next(c for c in cookies if c.startswith("dmarc_session="))
    assert "HttpOnly" in session_cookie and "samesite=lax" in session_cookie.lower()
    csrf_cookie = next(c for c in cookies if c.startswith("dmarc_csrf="))
    assert "HttpOnly" not in csrf_cookie
    body = login.json()
    assert body["user"]["email_verified"] is False
    assert body["current_organization"] is None
    client.headers["X-CSRF-Token"] = body["csrf_token"]

    # Unverified users can see who they are, but no organization data.
    assert client.get(f"{API}/auth/me").status_code == 200
    assert client.get(f"{API}/organizations").status_code == 403

    token = api.mailer.token_for("owner@acme.example")
    assert client.post(f"{API}/auth/verify-email", json={"token": token}).status_code == 200
    assert client.get(f"{API}/organizations").json() == []  # none yet

    created = client.post(f"{API}/organizations", json={"name": "Acme Inc"})
    assert created.status_code == 201, created.text
    assert created.json() == {
        "slug": "acme-inc",
        "name": "Acme Inc",
        "role": "owner",
        "status": "active",
    }
    # Creating it makes it current, so the user is working in it right away.
    assert client.get(f"{API}/auth/me").json()["current_organization"] == "acme-inc"
    with api.sessions() as db:
        assert db.scalars(select(OrganizationMember)).one().role == MemberRole.OWNER
    orgs = client.get(f"{API}/organizations")
    assert orgs.status_code == 200
    assert orgs.json() == [
        {"slug": "acme-inc", "name": "Acme Inc", "role": "owner", "status": "active"}
    ]
    # Verification links are single-use.
    assert client.post(f"{API}/auth/verify-email", json={"token": token}).status_code == 400


def test_register_does_not_reveal_existing_accounts(api: ApiHarness) -> None:
    body = {"email": "dup@acme.example", "password": PASSWORD}
    first = api.client().post(f"{API}/auth/register", json=body)
    second = api.client().post(
        f"{API}/auth/register", json=body | {"password": "another long password"}
    )
    assert (first.status_code, first.json()) == (second.status_code, second.json())
    assert [m.subject for m in api.mailer.to("dup@acme.example")] == [
        "Verify your email address",
        "You already have an account",
    ]
    with api.sessions() as db:
        assert db.scalar(select(func.count()).select_from(User)) == 1


@pytest.mark.parametrize(
    ("email", "password"),
    [
        ("not-an-email", PASSWORD),
        ("short@acme.example", "short"),
        ("same@acme.example", "same@acme.example"),
        ("long@acme.example", "x" * 129),
    ],
)
def test_invalid_registration_rejected(api: ApiHarness, email: str, password: str) -> None:
    resp = api.client().post(
        f"{API}/auth/register",
        json={"email": email, "password": password},
    )
    assert resp.status_code == 400
    assert api.mailer.sent == []


def test_login_errors_are_generic(api: ApiHarness) -> None:
    api.signup("owner@acme.example")
    client = api.client()
    wrong = client.post(
        f"{API}/auth/login", json={"email": "owner@acme.example", "password": "wrong password!"}
    )
    unknown = client.post(
        f"{API}/auth/login", json={"email": "nobody@acme.example", "password": PASSWORD}
    )
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_unauthenticated_requests_rejected(api: ApiHarness) -> None:
    client = api.client()
    assert client.get(f"{API}/auth/me").status_code == 401
    client.cookies.set("dmarc_session", "forged-session-token")
    assert client.get(f"{API}/auth/me").status_code == 401


def test_csrf_required_for_state_changes(api: ApiHarness) -> None:
    client = api.signup("owner@acme.example")
    csrf = client.headers.pop("X-CSRF-Token")

    assert client.post(f"{API}/auth/logout").status_code == 403
    assert client.post(f"{API}/auth/logout", headers={"X-CSRF-Token": "0" * 64}).status_code == 403
    assert client.get(f"{API}/auth/me").status_code == 200  # still logged in

    assert client.post(f"{API}/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 204
    assert client.get(f"{API}/auth/me").status_code == 401
    with api.sessions() as db:
        assert db.scalars(select(UserSession)).one().revoked_at is not None


def test_password_reset_flow(api: ApiHarness) -> None:
    old_client = api.signup("owner@acme.example")
    anon = api.client()

    assert (
        anon.post(f"{API}/auth/forgot-password", json={"email": "nobody@acme.example"}).status_code
        == 202
    )
    assert api.mailer.to("nobody@acme.example") == []

    assert (
        anon.post(f"{API}/auth/forgot-password", json={"email": "OWNER@acme.example"}).status_code
        == 202
    )
    token = api.mailer.token_for("owner@acme.example")

    weak = anon.post(f"{API}/auth/reset-password", json={"token": token, "password": "short"})
    assert weak.status_code == 400  # rejected without burning the token

    new_password = "a completely new passphrase"
    ok = anon.post(f"{API}/auth/reset-password", json={"token": token, "password": new_password})
    assert ok.status_code == 200
    assert (
        anon.post(
            f"{API}/auth/reset-password", json={"token": token, "password": new_password}
        ).status_code
        == 400
    )

    assert old_client.get(f"{API}/auth/me").status_code == 401  # all sessions revoked
    old = anon.post(f"{API}/auth/login", json={"email": "owner@acme.example", "password": PASSWORD})
    assert old.status_code == 401
    api.login(anon, "owner@acme.example", new_password)


def test_expired_links_rejected(api: ApiHarness) -> None:
    client = api.client()
    client.post(
        f"{API}/auth/register",
        json={"email": "owner@acme.example", "password": PASSWORD},
    )
    token = api.mailer.token_for("owner@acme.example")
    with api.sessions() as db:
        db.execute(update(UserToken).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
        db.commit()
    assert client.post(f"{API}/auth/verify-email", json={"token": token}).status_code == 400


def test_resend_verification_invalidates_previous_link(api: ApiHarness) -> None:
    client = api.signup("owner@acme.example", verify=False)
    first = api.mailer.token_for("owner@acme.example")
    assert client.post(f"{API}/auth/resend-verification").status_code == 202
    second = api.mailer.token_for("owner@acme.example")
    assert first != second
    assert client.post(f"{API}/auth/verify-email", json={"token": first}).status_code == 400
    assert client.post(f"{API}/auth/verify-email", json={"token": second}).status_code == 200


@pytest.mark.parametrize("column", ["last_seen_at", "expires_at"])
def test_idle_and_absolute_session_expiry(api: ApiHarness, column: str) -> None:
    client = api.signup("owner@acme.example")
    long_ago = datetime.now(UTC) - timedelta(days=60)
    with api.sessions() as db:
        db.execute(update(UserSession).values({column: long_ago}))
        db.commit()
    assert client.get(f"{API}/auth/me").status_code == 401


def test_login_is_rate_limited_per_email(api: ApiHarness) -> None:
    api.signup("owner@acme.example")
    client = api.client()
    bad = {"email": "owner@acme.example", "password": "wrong password!"}
    # Limit: 10 attempts per email per 15 minutes. signup() already used one.
    statuses = [client.post(f"{API}/auth/login", json=bad).status_code for _ in range(9)]
    assert statuses == [401] * 9
    assert client.post(f"{API}/auth/login", json=bad).status_code == 429
    # Even the right password is refused while limited.
    good = {"email": "owner@acme.example", "password": PASSWORD}
    assert client.post(f"{API}/auth/login", json=good).status_code == 429


def test_sign_up_is_rate_limited_per_email(api: ApiHarness) -> None:
    # A new IP each time doesn't get around it, and nor does the address in capitals.
    def register(ip: str, email: str) -> int:
        client = TestClient(api.app, client=(ip, 50000))
        body = {"email": email, "password": PASSWORD}
        return client.post(f"{API}/auth/register", json=body).status_code

    assert [register(f"192.0.2.{n}", "owner@acme.example") for n in range(5)] == [202] * 5
    sent = len(api.mailer.sent)
    assert register("192.0.2.9", "Owner@Acme.example") == 429
    assert len(api.mailer.sent) == sent  # no email either
    assert register("192.0.2.9", "other@acme.example") == 202


def test_sign_up_is_rate_limited_per_ip(api: ApiHarness) -> None:
    client = api.client()
    statuses = [
        client.post(
            f"{API}/auth/register", json={"email": f"user{n}@acme.example", "password": PASSWORD}
        ).status_code
        for n in range(11)
    ]
    assert statuses == [202] * 10 + [429]


def test_sign_up_check_is_off_without_keys(
    api: ApiHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "turnstile_site_key", "site-key")
    monkeypatch.setattr(get_settings(), "turnstile_secret_key", SecretStr(""))
    monkeypatch.setattr(turnstile.httpx, "post", lambda *a, **k: pytest.fail("called Cloudflare"))
    assert api.client().get(f"{API}/auth/register").json() == {"turnstile_site_key": None}
    api.signup("owner@acme.example")


@pytest.mark.parametrize(
    ("answer", "status"),
    [
        (httpx.Response(200, json={"success": True, "error-codes": []}), 202),
        (
            httpx.Response(200, json={"success": False, "error-codes": ["missing-input-response"]}),
            400,
        ),
        (
            httpx.Response(200, json={"success": False, "error-codes": ["timeout-or-duplicate"]}),
            400,
        ),
        # Nothing a token can cause lets a bot through.
        (httpx.Response(400, json={"success": False, "error-codes": ["bad-request"]}), 400),
        (httpx.Response(403, text="<html>blocked</html>"), 400),
        # Cloudflare is down, or our secret key is wrong: people can still sign up.
        (httpx.ConnectTimeout("no answer"), 202),
        (httpx.Response(503, text="<html>down</html>"), 202),
        (httpx.Response(200, json={"success": False, "error-codes": ["internal-error"]}), 202),
        (
            httpx.Response(400, json={"success": False, "error-codes": ["invalid-input-secret"]}),
            202,
        ),
    ],
)
def test_sign_up_asks_cloudflare(
    api: ApiHarness,
    monkeypatch: pytest.MonkeyPatch,
    answer: httpx.Response | Exception,
    status: int,
) -> None:
    asked = []

    def post(url: str, *, data: dict[str, str], timeout: float) -> httpx.Response:
        asked.append(data)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(get_settings(), "turnstile_site_key", "site-key")
    monkeypatch.setattr(get_settings(), "turnstile_secret_key", SecretStr("the-secret"))
    monkeypatch.setattr(turnstile.httpx, "post", post)
    client = api.client()
    assert client.get(f"{API}/auth/register").json() == {"turnstile_site_key": "site-key"}
    body = {"email": "new@acme.example", "password": PASSWORD, "turnstile_token": "pass"}
    assert client.post(f"{API}/auth/register", json=body).status_code == status
    assert asked == [{"secret": "the-secret", "response": "pass"}]
    signed_up = status == 202
    assert len(api.mailer.sent) == signed_up  # refused: no account and no email
    with api.sessions() as db:
        assert db.scalar(select(func.count()).select_from(User)) == signed_up


def test_secrets_never_logged(api: ApiHarness, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    client = api.signup("owner@acme.example")
    session_token = client.cookies.get("dmarc_session")
    client.post(f"{API}/auth/forgot-password", json={"email": "owner@acme.example"})
    reset_token = api.mailer.token_for("owner@acme.example")
    client.post(
        f"{API}/auth/reset-password",
        json={"token": reset_token, "password": "another long passphrase"},
    )

    secrets_seen = [PASSWORD, "another long passphrase", reset_token, session_token]
    for secret in secrets_seen:
        assert secret and secret not in caplog.text
    with api.sessions() as db:
        details = " ".join(str(a.details) for a in db.scalars(select(AuditLog)))
        stored_tokens = " ".join(t.token_hash for t in db.scalars(select(UserToken)))
    for secret in secrets_seen:
        assert secret not in details and secret not in stored_tokens


def test_a_user_keeps_a_time_zone_or_goes_back_to_the_devices(api: ApiHarness) -> None:
    client = api.signup("owner@acme.example")
    other = api.signup("other@beta.example", "Beta")
    url = f"{API}/auth/me"
    assert client.get(url).json()["user"]["time_zone"] is None
    for zone in ("America/Argentina/Buenos_Aires", "Etc/GMT+5", "UTC", None, "Asia/Kolkata"):
        resp = client.patch(url, json={"time_zone": zone})
        assert resp.status_code == 200 and resp.json()["user"]["time_zone"] == zone
    for bad in ("<b>", "a/b/c/d", "", "x" * 65):
        assert client.patch(url, json={"time_zone": bad}).status_code == 422, bad
    assert client.patch(url, json={}).status_code == 422
    assert client.get(url).json()["user"]["time_zone"] == "Asia/Kolkata"
    assert other.get(url).json()["user"]["time_zone"] is None
    assert api.client().patch(url, json={"time_zone": "UTC"}).status_code == 401
