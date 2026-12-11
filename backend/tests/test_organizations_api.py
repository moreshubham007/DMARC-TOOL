"""Phase 2: organization context, roles, invitations and tenant isolation through the API."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from app.database.models import Organization
from app.database.models.enums import OrganizationStatus
from tests.conftest import ApiHarness

pytestmark = pytest.mark.integration

API = "/api/v1"


def _members(client: TestClient) -> dict[str, dict[str, object]]:
    resp = client.get(f"{API}/organizations/current/members")
    assert resp.status_code == 200, resp.text
    return {m["email"]: m for m in resp.json()}


def _invite_and_join(api: ApiHarness, inviter: TestClient, email: str, role: str) -> TestClient:
    assert (
        inviter.post(
            f"{API}/organizations/current/invitations", json={"email": email, "role": role}
        ).status_code
        == 202
    )
    invite_token = api.mailer.token_for(email)
    client = api.signup(email, organization=f"{email.split('@')[0]} personal")
    resp = client.post(f"{API}/invitations/accept", json={"token": invite_token})
    assert resp.status_code == 200, resp.text
    return client


@pytest.fixture
def owner_a(api: ApiHarness) -> TestClient:
    return api.signup("owner@acme.example", "Acme")


@pytest.fixture
def owner_b(api: ApiHarness) -> TestClient:
    return api.signup("owner@beta.example", "Beta")


# --- tenant isolation


def test_users_only_see_their_own_organizations(owner_a: TestClient, owner_b: TestClient) -> None:
    assert [o["slug"] for o in owner_a.get(f"{API}/organizations").json()] == ["acme"]
    assert [o["slug"] for o in owner_b.get(f"{API}/organizations").json()] == ["beta"]
    assert set(_members(owner_a)) == {"owner@acme.example"}


def test_cannot_switch_into_a_foreign_organization(
    owner_a: TestClient, owner_b: TestClient
) -> None:
    assert owner_a.post(f"{API}/organizations/current", json={"slug": "beta"}).status_code == 404
    assert owner_a.get(f"{API}/organizations/current").json()["slug"] == "acme"


def test_cross_tenant_member_update_and_delete_fail(
    owner_a: TestClient, owner_b: TestClient
) -> None:
    b_member_id = _members(owner_b)["owner@beta.example"]["id"]
    url = f"{API}/organizations/current/members/{b_member_id}"
    assert owner_a.patch(url, json={"role": "viewer"}).status_code == 404
    assert owner_a.delete(url).status_code == 404
    assert _members(owner_b)["owner@beta.example"]["role"] == "owner"  # untouched


def test_responses_do_not_expose_organization_ids(owner_a: TestClient) -> None:
    me = owner_a.get(f"{API}/auth/me").json()
    current = owner_a.get(f"{API}/organizations/current").json()
    assert set(current) == {"slug", "name", "status", "role"}
    assert "id" not in me["organizations"][0]


def test_suspended_organization_is_inaccessible(api: ApiHarness, owner_a: TestClient) -> None:
    with api.sessions() as db:
        db.execute(update(Organization).values(status=OrganizationStatus.SUSPENDED))
        db.commit()
    assert owner_a.get(f"{API}/organizations/current").status_code == 403
    assert owner_a.get(f"{API}/organizations/current/members").status_code == 403


# --- invitations


def test_invited_admin_joins_with_correct_role(api: ApiHarness, owner_a: TestClient) -> None:
    admin = _invite_and_join(api, owner_a, "alice@acme.example", "admin")
    current = admin.get(f"{API}/organizations/current").json()
    assert (current["slug"], current["role"]) == ("acme", "admin")
    assert _members(owner_a)["alice@acme.example"]["role"] == "admin"
    # Alice also has her own organization and can switch between them.
    assert len(admin.get(f"{API}/organizations").json()) == 2


def test_invitation_is_bound_to_the_invited_email(api: ApiHarness, owner_a: TestClient) -> None:
    owner_a.post(
        f"{API}/organizations/current/invitations",
        json={"email": "alice@acme.example", "role": "viewer"},
    )
    token = api.mailer.token_for("alice@acme.example")
    mallory = api.signup("mallory@evil.example", "Evil")
    assert mallory.post(f"{API}/invitations/accept", json={"token": token}).status_code == 403

    unverified = api.signup("alice@acme.example", "Alice", verify=False)
    assert unverified.post(f"{API}/invitations/accept", json={"token": token}).status_code == 403


def test_invitee_is_not_a_member_until_verified_and_accepted(
    api: ApiHarness, owner_a: TestClient
) -> None:
    owner_a.post(
        f"{API}/organizations/current/invitations",
        json={"email": "alice@acme.example", "role": "viewer"},
    )
    token = api.mailer.token_for("alice@acme.example")
    assert set(_members(owner_a)) == {"owner@acme.example"}  # invited only

    alice = api.signup("alice@acme.example", "Alice", verify=False)
    assert alice.post(f"{API}/invitations/accept", json={"token": token}).status_code == 403
    assert set(_members(owner_a)) == {"owner@acme.example"}  # signed up, not verified

    verify = {"token": api.mailer.token_for("alice@acme.example")}  # the verification email
    assert alice.post(f"{API}/auth/verify-email", json=verify).status_code == 200
    assert set(_members(owner_a)) == {"owner@acme.example"}  # verified, not accepted
    assert alice.post(f"{API}/invitations/accept", json={"token": token}).status_code == 200
    assert set(_members(owner_a)) == {"owner@acme.example", "alice@acme.example"}


def _invitations(client: TestClient) -> dict[str, dict[str, object]]:
    resp = client.get(f"{API}/organizations/current/invitations")
    assert resp.status_code == 200, resp.text
    return {i["email"]: i for i in resp.json()}


def test_cancelled_invitation_disappears_and_its_link_stops_working(
    api: ApiHarness, owner_a: TestClient
) -> None:
    invite = {"email": "alice@acme.example", "role": "analyst"}
    owner_a.post(f"{API}/organizations/current/invitations", json=invite)
    token = api.mailer.token_for("alice@acme.example")
    pending = _invitations(owner_a)
    assert pending["alice@acme.example"]["role"] == "analyst"

    url = f"{API}/organizations/current/invitations/{pending['alice@acme.example']['id']}"
    assert owner_a.delete(url).status_code == 204
    assert _invitations(owner_a) == {}
    assert owner_a.delete(url).status_code == 404  # already cancelled

    alice = api.signup("alice@acme.example", "Alice")
    assert alice.post(f"{API}/invitations/accept", json={"token": token}).status_code == 400
    assert set(_members(owner_a)) == {"owner@acme.example"}


def test_only_the_inviting_organizations_managers_can_cancel(
    api: ApiHarness, owner_a: TestClient, owner_b: TestClient
) -> None:
    owner_a.post(
        f"{API}/organizations/current/invitations",
        json={"email": "boss@acme.example", "role": "owner"},
    )
    invitation_id = _invitations(owner_a)["boss@acme.example"]["id"]
    url = f"{API}/organizations/current/invitations/{invitation_id}"

    assert owner_b.delete(url).status_code == 404  # another organization
    assert _invitations(owner_b) == {}

    admin = _invite_and_join(api, owner_a, "alice@acme.example", "admin")
    assert admin.delete(url).status_code == 403  # admins cannot manage owner invitations
    viewer = _invite_and_join(api, owner_a, "victor@acme.example", "viewer")
    assert viewer.get(f"{API}/organizations/current/invitations").status_code == 403
    assert viewer.delete(url).status_code == 403
    assert "boss@acme.example" in _invitations(owner_a)  # still open


def test_invitation_links_are_single_use_and_replaced(api: ApiHarness, owner_a: TestClient) -> None:
    invite = {"email": "alice@acme.example", "role": "viewer"}
    owner_a.post(f"{API}/organizations/current/invitations", json=invite)
    first = api.mailer.token_for("alice@acme.example")
    owner_a.post(f"{API}/organizations/current/invitations", json=invite)  # re-send
    second = api.mailer.token_for("alice@acme.example")

    alice = api.signup("alice@acme.example", "Alice")
    assert alice.post(f"{API}/invitations/accept", json={"token": first}).status_code == 400
    assert alice.post(f"{API}/invitations/accept", json={"token": second}).status_code == 200
    assert alice.post(f"{API}/invitations/accept", json={"token": second}).status_code == 400
    assert (
        owner_a.post(f"{API}/organizations/current/invitations", json=invite).status_code == 409
    )  # already a member


# --- roles


def test_admin_cannot_manage_owners_or_org_settings(api: ApiHarness, owner_a: TestClient) -> None:
    admin = _invite_and_join(api, owner_a, "alice@acme.example", "admin")
    owner_id = _members(admin)["owner@acme.example"]["id"]

    assert (
        admin.post(
            f"{API}/organizations/current/invitations",
            json={"email": "bob@acme.example", "role": "owner"},
        ).status_code
        == 403
    )
    assert (
        admin.post(
            f"{API}/organizations/current/invitations",
            json={"email": "bob@acme.example", "role": "analyst"},
        ).status_code
        == 202
    )
    assert (
        admin.patch(
            f"{API}/organizations/current/members/{owner_id}", json={"role": "viewer"}
        ).status_code
        == 403
    )
    assert admin.delete(f"{API}/organizations/current/members/{owner_id}").status_code == 403
    assert admin.patch(f"{API}/organizations/current", json={"name": "Hijacked"}).status_code == 403
    assert (
        owner_a.patch(f"{API}/organizations/current", json={"name": "Acme Corp"}).json()["name"]
        == "Acme Corp"
    )


def test_viewer_is_read_only_but_can_leave(api: ApiHarness, owner_a: TestClient) -> None:
    viewer = _invite_and_join(api, owner_a, "victor@acme.example", "viewer")
    members = _members(viewer)
    owner_id, self_id = members["owner@acme.example"]["id"], members["victor@acme.example"]["id"]

    assert (
        viewer.post(
            f"{API}/organizations/current/invitations",
            json={"email": "x@acme.example", "role": "viewer"},
        ).status_code
        == 403
    )
    assert (
        viewer.patch(
            f"{API}/organizations/current/members/{self_id}", json={"role": "owner"}
        ).status_code
        == 403
    )
    assert viewer.delete(f"{API}/organizations/current/members/{owner_id}").status_code == 403
    assert viewer.patch(f"{API}/organizations/current", json={"name": "x"}).status_code == 403

    assert viewer.delete(f"{API}/organizations/current/members/{self_id}").status_code == 204
    assert viewer.get(f"{API}/organizations/current").status_code == 403
    assert "victor@acme.example" not in _members(owner_a)


def test_organization_always_keeps_an_owner(api: ApiHarness, owner_a: TestClient) -> None:
    self_id = _members(owner_a)["owner@acme.example"]["id"]
    url = f"{API}/organizations/current/members/{self_id}"
    assert owner_a.patch(url, json={"role": "admin"}).status_code == 409
    assert owner_a.delete(url).status_code == 409

    alice = _invite_and_join(api, owner_a, "alice@acme.example", "admin")
    alice_id = _members(owner_a)["alice@acme.example"]["id"]
    assert (
        owner_a.patch(
            f"{API}/organizations/current/members/{alice_id}", json={"role": "owner"}
        ).status_code
        == 200
    )
    assert owner_a.patch(url, json={"role": "admin"}).status_code == 200
    assert alice.get(f"{API}/organizations/current").json()["role"] == "owner"


def test_removed_member_loses_access_immediately(api: ApiHarness, owner_a: TestClient) -> None:
    alice = _invite_and_join(api, owner_a, "alice@acme.example", "analyst")
    assert alice.get(f"{API}/organizations/current/members").status_code == 200
    alice_id = _members(owner_a)["alice@acme.example"]["id"]
    assert owner_a.delete(f"{API}/organizations/current/members/{alice_id}").status_code == 204
    assert alice.get(f"{API}/organizations/current/members").status_code == 403


# --- creating an organization (post-verification onboarding)


def test_verified_user_with_none_creates_their_first_organization(api: ApiHarness) -> None:
    client = api.signup("solo@acme.example", organization=None)
    assert client.get(f"{API}/organizations").json() == []
    assert client.get(f"{API}/organizations/current").status_code == 403  # none selected yet

    resp = client.post(f"{API}/organizations", json={"name": "Solo Industries"})
    assert resp.status_code == 201, resp.text
    assert resp.json()["role"] == "owner" and resp.json()["slug"] == "solo-industries"
    assert client.get(f"{API}/organizations/current").json()["name"] == "Solo Industries"
    # Being the owner, they can immediately use it.
    assert client.post(f"{API}/domains", json={"domain": "solo.example"}).status_code == 201


def test_creating_a_second_organization_does_not_disturb_the_first(owner_a: TestClient) -> None:
    assert owner_a.post(f"{API}/organizations", json={"name": "Acme"}).status_code == 201
    slugs = sorted(o["slug"] for o in owner_a.get(f"{API}/organizations").json())
    assert slugs[0] == "acme" and slugs[1].startswith("acme-")  # same name, distinct slug
    assert owner_a.get(f"{API}/organizations/current").json()["slug"] == slugs[1]


def test_unverified_users_cannot_create_an_organization(api: ApiHarness) -> None:
    client = api.signup("new@acme.example", organization=None, verify=False)
    assert client.post(f"{API}/organizations", json={"name": "Too Early"}).status_code == 403
    assert api.client().post(f"{API}/organizations", json={"name": "Anon"}).status_code == 401


def test_organization_name_is_validated(api: ApiHarness) -> None:
    client = api.signup("solo@acme.example", organization=None)
    for name in ("", "x", " ", "y" * 201):
        assert client.post(f"{API}/organizations", json={"name": name}).status_code in (400, 422)
    assert client.get(f"{API}/organizations").json() == []


def test_organization_creation_is_rate_limited(api: ApiHarness) -> None:
    client = api.signup("spam@acme.example", organization=None)
    codes = [
        client.post(f"{API}/organizations", json={"name": f"Org {i}"}).status_code for i in range(6)
    ]
    assert codes.count(201) == 5 and codes[-1] == 429
