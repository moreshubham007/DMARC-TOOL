"""Platform admin API: a cross-tenant super-admin, reached only through
User.is_platform_admin. Deliberately NOT scoped to one organization — that is what
every test here is checking, alongside the deletion safety rules.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database.models import User
from tests.conftest import PASSWORD, ApiHarness

pytestmark = pytest.mark.integration

API = "/api/v1"


def _promote(api: ApiHarness, email: str) -> None:
    with api.sessions() as db:
        user = db.scalars(select(User).where(User.email == email)).one()
        user.is_platform_admin = True
        db.commit()


def _invite_and_join(api: ApiHarness, inviter: TestClient, email: str, role: str) -> TestClient:
    assert (
        inviter.post(
            f"{API}/organizations/current/invitations", json={"email": email, "role": role}
        ).status_code
        == 202
    )
    token = api.mailer.token_for(email)
    client = api.signup(email, organization=f"{email.split('@')[0]} personal")
    assert client.post(f"{API}/invitations/accept", json={"token": token}).status_code == 200
    return client


@pytest.fixture
def admin(api: ApiHarness) -> TestClient:
    client = api.signup("root@platform.example", "Root")
    _promote(api, "root@platform.example")
    return client


@pytest.fixture
def owner_a(api: ApiHarness) -> TestClient:
    return api.signup("owner@acme.example", "Acme")


# --------------------------------------------------------------------------- access control


def test_only_platform_admins_can_use_any_platform_route(owner_a: TestClient) -> None:
    # Being the owner of (even several) organizations grants nothing here.
    for method, path in [
        ("GET", "/platform/organizations"),
        ("POST", "/platform/organizations"),
        ("GET", "/platform/users"),
        ("POST", "/platform/users"),
        ("POST", "/platform/organizations/00000000-0000-0000-0000-000000000000/members"),
        ("DELETE", "/platform/organizations/00000000-0000-0000-0000-000000000000/members/x"),
        ("GET", "/platform/ai"),
        ("PUT", "/platform/ai"),
        ("POST", "/platform/ai/test"),
        ("DELETE", "/platform/ai"),
    ]:
        assert owner_a.request(method, f"{API}{path}", json={}).status_code == 403


def test_anonymous_users_get_401_not_403(api: ApiHarness) -> None:
    assert api.client().get(f"{API}/platform/organizations").status_code == 401


# --------------------------------------------------------------------------- organizations


def test_list_and_search_organizations(
    admin: TestClient, owner_a: TestClient, api: ApiHarness
) -> None:
    api.signup("owner@beta.example", "Beta Corp")
    owner_a.post(f"{API}/domains", json={"domain": "acme.example"})

    resp = admin.get(f"{API}/platform/organizations", params={"page_size": 100})
    assert resp.status_code == 200, resp.text
    by_slug = {o["slug"]: o for o in resp.json()["items"]}
    assert by_slug["acme"]["domain_count"] == 1
    assert by_slug["acme"]["member_count"] == 1
    assert by_slug["acme"]["owner_email"] == "owner@acme.example"
    assert by_slug["beta-corp"]["domain_count"] == 0

    search = admin.get(f"{API}/platform/organizations", params={"search": "beta"}).json()
    assert [o["slug"] for o in search["items"]] == ["beta-corp"]


def test_organization_detail_lists_members_and_domains(
    admin: TestClient, owner_a: TestClient, api: ApiHarness
) -> None:
    _invite_and_join(api, owner_a, "alice@acme.example", "admin")
    owner_a.post(f"{API}/domains", json={"domain": "acme.example"})
    org_id = admin.get(f"{API}/platform/organizations", params={"search": "acme"}).json()["items"][
        0
    ]["id"]

    detail = admin.get(f"{API}/platform/organizations/{org_id}").json()
    assert detail["domain_names"] == ["acme.example"]
    emails = {m["email"]: m["role"] for m in detail["members"]}
    assert emails == {"owner@acme.example": "owner", "alice@acme.example": "admin"}


def test_create_organization_for_an_existing_verified_user(
    admin: TestClient, api: ApiHarness
) -> None:
    api.signup("future-owner@acme.example", "Temp Org")  # verifies the email

    resp = admin.post(
        f"{API}/platform/organizations",
        json={"name": "Brand New Co", "owner_email": "Future-Owner@acme.example"},
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["owner_email"] == "future-owner@acme.example"

    owner_client = api.client()
    api.login(owner_client, "future-owner@acme.example")
    slugs = {o["slug"] for o in owner_client.get(f"{API}/organizations").json()}
    assert "brand-new-co" in slugs


def test_create_organization_requires_an_existing_user(admin: TestClient, api: ApiHarness) -> None:
    assert (
        admin.post(
            f"{API}/platform/organizations",
            json={"name": "Ghost Co", "owner_email": "nobody@acme.example"},
        ).status_code
        == 404
    )

    client = api.client()
    resp = client.post(
        f"{API}/auth/register",
        json={"email": "unverified@acme.example", "password": "a long enough password"},
    )
    assert resp.status_code == 202, resp.text
    assert (
        admin.post(
            f"{API}/platform/organizations",
            json={"name": "Ghost Co", "owner_email": "unverified@acme.example"},
        ).status_code
        == 201  # allowed; they still cannot use it until they verify
    )


def test_suspend_and_reactivate_organization(
    admin: TestClient, owner_a: TestClient, api: ApiHarness
) -> None:
    org_id = admin.get(f"{API}/platform/organizations", params={"search": "acme"}).json()["items"][
        0
    ]["id"]

    assert admin.post(f"{API}/platform/organizations/{org_id}/suspend").status_code == 200
    assert owner_a.get(f"{API}/organizations/current").status_code == 403  # locked out immediately
    assert admin.get(f"{API}/platform/organizations/{org_id}").json()["status"] == "suspended"

    assert admin.post(f"{API}/platform/organizations/{org_id}/reactivate").status_code == 200
    assert owner_a.get(f"{API}/organizations/current").status_code == 200

    import uuid

    assert admin.post(f"{API}/platform/organizations/{uuid.uuid4()}/suspend").status_code == 404


def test_cannot_delete_an_organization_that_ever_had_a_domain(
    admin: TestClient, owner_a: TestClient
) -> None:
    created = owner_a.post(f"{API}/domains", json={"domain": "acme.example"}).json()
    org_id = admin.get(f"{API}/platform/organizations", params={"search": "acme"}).json()["items"][
        0
    ]["id"]

    owner_a.delete(f"{API}/domains/{created['domain']['id']}")  # disabled, row still exists
    resp = admin.delete(f"{API}/platform/organizations/{org_id}")
    assert resp.status_code == 409
    assert "only be suspended" in resp.json()["detail"]
    assert admin.get(f"{API}/platform/organizations/{org_id}").status_code == 200  # untouched


def test_deletes_an_empty_organization(admin: TestClient, api: ApiHarness) -> None:
    api.signup("owner@nothing.example", "Empty Org")
    org_id = admin.get(f"{API}/platform/organizations", params={"search": "empty"}).json()["items"][
        0
    ]["id"]

    assert admin.delete(f"{API}/platform/organizations/{org_id}").status_code == 204
    assert admin.get(f"{API}/platform/organizations/{org_id}").status_code == 404
    assert (
        admin.get(f"{API}/platform/organizations", params={"search": "empty"}).json()["total"] == 0
    )


# --------------------------------------------------------------------------- users


def test_list_and_search_users(admin: TestClient, owner_a: TestClient) -> None:
    resp = admin.get(f"{API}/platform/users", params={"search": "owner@acme"})
    assert resp.status_code == 200, resp.text
    (user,) = resp.json()["items"]
    assert user["email"] == "owner@acme.example"
    assert user["organization_count"] == 1
    assert user["email_verified"] is True


def test_user_detail_lists_their_organizations(
    admin: TestClient, owner_a: TestClient, api: ApiHarness
) -> None:
    # _invite_and_join self-registers a brand-new "<name> personal" org per invitee
    # (same helper used in test_organizations_api.py), so alice is already a member of
    # two organizations after one call: that one, and the inviter's.
    alice = _invite_and_join(api, owner_a, "alice@acme.example", "viewer")
    assert (
        admin.post(
            f"{API}/organizations/current/invitations",
            json={"email": "alice@acme.example", "role": "analyst"},
        ).status_code
        == 202
    )
    token = api.mailer.token_for("alice@acme.example")
    assert alice.post(f"{API}/invitations/accept", json={"token": token}).status_code == 200

    user_id = admin.get(f"{API}/platform/users", params={"search": "alice"}).json()["items"][0][
        "id"
    ]
    detail = admin.get(f"{API}/platform/users/{user_id}").json()
    roles = {o["name"]: o["role"] for o in detail["organizations"]}
    assert roles == {"Acme": "viewer", "Root": "analyst", "alice personal": "owner"}


def test_suspend_user_blocks_login_immediately(
    admin: TestClient, owner_a: TestClient, api: ApiHarness
) -> None:
    user_id = admin.get(f"{API}/platform/users", params={"search": "owner@acme"}).json()["items"][
        0
    ]["id"]
    assert admin.post(f"{API}/platform/users/{user_id}/suspend").status_code == 200
    assert owner_a.get(f"{API}/auth/me").status_code == 401  # existing session is now rejected

    login = api.client().post(
        f"{API}/auth/login", json={"email": "owner@acme.example", "password": PASSWORD}
    )
    assert login.status_code == 401  # suspended accounts cannot log back in either

    assert admin.post(f"{API}/platform/users/{user_id}/reactivate").status_code == 200
    new_client = api.login(api.client(), "owner@acme.example")
    assert new_client.get(f"{API}/auth/me").status_code == 200


def test_platform_admin_cannot_suspend_or_delete_themselves(admin: TestClient) -> None:
    me = admin.get(f"{API}/auth/me").json()
    self_id = admin.get(f"{API}/platform/users", params={"search": me["user"]["email"]}).json()[
        "items"
    ][0]["id"]
    assert admin.post(f"{API}/platform/users/{self_id}/suspend").status_code == 400
    assert admin.delete(f"{API}/platform/users/{self_id}").status_code == 400


def test_cannot_delete_the_sole_owner_of_an_organization(
    admin: TestClient, owner_a: TestClient
) -> None:
    user_id = admin.get(f"{API}/platform/users", params={"search": "owner@acme"}).json()["items"][
        0
    ]["id"]
    resp = admin.delete(f"{API}/platform/users/{user_id}")
    assert resp.status_code == 409
    assert "sole owner" in resp.json()["detail"]
    assert admin.get(f"{API}/platform/users/{user_id}").status_code == 200  # untouched


def test_deletes_a_user_who_is_not_a_sole_owner(
    admin: TestClient, owner_a: TestClient, api: ApiHarness
) -> None:
    viewer = _invite_and_join(api, owner_a, "victor@acme.example", "viewer")
    # Signing up also makes victor the sole owner of their own "victor personal" org.
    # Delete that empty organization first, same as an admin cleaning up a dead account.
    personal_id = admin.get(f"{API}/platform/organizations", params={"search": "victor"}).json()[
        "items"
    ][0]["id"]
    assert admin.delete(f"{API}/platform/organizations/{personal_id}").status_code == 204

    user_id = admin.get(f"{API}/platform/users", params={"search": "victor"}).json()["items"][0][
        "id"
    ]
    assert admin.delete(f"{API}/platform/users/{user_id}").status_code == 204
    assert admin.get(f"{API}/platform/users/{user_id}").status_code == 404
    assert viewer.get(f"{API}/auth/me").status_code == 401  # their session is gone too


def test_deleting_a_user_does_not_erase_their_past_audit_entries(
    admin: TestClient, owner_a: TestClient, api: ApiHarness
) -> None:
    _invite_and_join(api, owner_a, "victor@acme.example", "viewer")
    personal_id = admin.get(f"{API}/platform/organizations", params={"search": "victor"}).json()[
        "items"
    ][0]["id"]
    admin.delete(f"{API}/platform/organizations/{personal_id}")
    user_id = admin.get(f"{API}/platform/users", params={"search": "victor"}).json()["items"][0][
        "id"
    ]
    assert admin.delete(f"{API}/platform/users/{user_id}").status_code == 204

    log = owner_a.get(f"{API}/organizations/current/audit-log").json()["items"]
    joined = next(e for e in log if e["action"] == "member.joined")
    # The historical entry survives deletion; only the dangling actor link is cleared.
    assert joined["actor_email"] is None


# --------------------------------------------------------------------------- users and membership


def _org_id(admin: TestClient, search: str) -> str:
    return admin.get(f"{API}/platform/organizations", params={"search": search}).json()["items"][0][
        "id"
    ]


def test_create_user_sends_a_set_password_link_that_verifies(
    admin: TestClient, api: ApiHarness
) -> None:
    resp = admin.post(f"{API}/platform/users", json={"email": "New@Acme.example", "full_name": "N"})
    assert resp.status_code == 201, resp.text
    assert resp.json()["email"] == "new@acme.example" and resp.json()["email_verified"] is False
    client = api.client()
    # No password works until they choose one.
    assert (
        client.post(
            f"{API}/auth/login", json={"email": "new@acme.example", "password": PASSWORD}
        ).status_code
        == 401
    )

    token = api.mailer.token_for("new@acme.example")
    assert (
        client.post(
            f"{API}/auth/reset-password", json={"token": token, "password": PASSWORD}
        ).status_code
        == 200
    )
    api.login(client, "new@acme.example")
    assert client.get(f"{API}/auth/me").json()["user"]["email_verified"] is True

    duplicate = admin.post(f"{API}/platform/users", json={"email": "new@acme.example"})
    assert duplicate.status_code == 409


def test_add_and_remove_members(admin: TestClient, owner_a: TestClient, api: ApiHarness) -> None:
    org_id = _org_id(admin, "acme")
    admin.post(f"{API}/platform/users", json={"email": "bob@acme.example"})
    path = f"{API}/platform/organizations/{org_id}/members"

    added = admin.post(path, json={"email": "Bob@acme.example", "role": "analyst"})
    assert added.status_code == 201, added.text
    assert added.json()["role"] == "analyst"
    assert admin.post(path, json={"email": "bob@acme.example", "role": "viewer"}).status_code == 409
    assert (
        admin.post(path, json={"email": "ghost@acme.example", "role": "viewer"}).status_code == 404
    )
    members = {
        m["email"]: m for m in admin.get(f"{API}/platform/organizations/{org_id}").json()["members"]
    }
    assert members["bob@acme.example"]["role"] == "analyst"

    assert admin.delete(f"{path}/{added.json()['id']}").status_code == 204
    members = {
        m["email"]: m for m in admin.get(f"{API}/platform/organizations/{org_id}").json()["members"]
    }
    assert "bob@acme.example" not in members

    # The last owner cannot be removed.
    owner_member = members["owner@acme.example"]["id"]
    assert admin.delete(f"{path}/{owner_member}").status_code == 409
    # A member id from another organization is not found here.
    other_org = _org_id(admin, "root")
    assert (
        admin.delete(f"{API}/platform/organizations/{other_org}/members/{owner_member}").status_code
        == 404
    )


def test_removed_member_loses_access_immediately(
    admin: TestClient, owner_a: TestClient, api: ApiHarness
) -> None:
    carol = _invite_and_join(api, owner_a, "carol@acme.example", "viewer")
    carol.post(f"{API}/organizations/current", json={"slug": "acme"})
    assert carol.get(f"{API}/domains").status_code == 200

    org_id = _org_id(admin, "acme")
    member_id = next(
        m["id"]
        for m in admin.get(f"{API}/platform/organizations/{org_id}").json()["members"]
        if m["email"] == "carol@acme.example"
    )
    assert (
        admin.delete(f"{API}/platform/organizations/{org_id}/members/{member_id}").status_code
        == 204
    )
    assert carol.get(f"{API}/domains").status_code in (403, 409)
