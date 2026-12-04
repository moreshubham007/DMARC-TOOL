"""Owner-only organization settings: audit log and ownership transfer.

These stay inside the existing tenant-isolation model: no new role, no cross-tenant
access. Only the 'owner' role can reach them; admins get the same 403 as any other
restricted action.
"""

import pytest
from fastapi.testclient import TestClient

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
    token = api.mailer.token_for(email)
    client = api.signup(email, organization=f"{email.split('@')[0]} personal")
    assert client.post(f"{API}/invitations/accept", json={"token": token}).status_code == 200
    return client


@pytest.fixture
def owner_a(api: ApiHarness) -> TestClient:
    return api.signup("owner@acme.example", "Acme")


@pytest.fixture
def owner_b(api: ApiHarness) -> TestClient:
    return api.signup("owner@beta.example", "Beta")


# --- audit log


def test_owner_sees_recorded_actions_for_their_organization(
    api: ApiHarness, owner_a: TestClient
) -> None:
    _invite_and_join(api, owner_a, "alice@acme.example", "admin")
    owner_a.patch(f"{API}/organizations/current", json={"name": "Acme Renamed"})

    resp = owner_a.get(f"{API}/organizations/current/audit-log")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    actions = [e["action"] for e in body["items"]]
    assert "organization.updated" in actions
    assert "member.invited" in actions
    assert "member.joined" in actions
    assert "organization.created" in actions
    # Newest first.
    created_at = [e["created_at"] for e in body["items"]]
    assert created_at == sorted(created_at, reverse=True)
    # No secrets or tokens ever appear in the recorded details.
    blob = str(body)
    assert "token" not in blob.lower() and "password" not in blob.lower()


def test_audit_log_is_tenant_scoped_and_paginated(api: ApiHarness, owner_a: TestClient) -> None:
    owner_b = api.signup("owner@beta.example", "Beta")
    owner_b.patch(f"{API}/organizations/current", json={"name": "Beta Renamed"})

    acme_log = owner_a.get(f"{API}/organizations/current/audit-log").json()
    assert all("Beta" not in str(e) for e in acme_log["items"])

    assert (
        owner_a.get(f"{API}/organizations/current/audit-log", params={"page_size": 1})
        .json()["items"]
        .__len__()
        == 1
    )
    assert (
        owner_a.get(f"{API}/organizations/current/audit-log", params={"page_size": 101}).status_code
        == 422
    )


def test_only_owners_can_view_the_audit_log(api: ApiHarness, owner_a: TestClient) -> None:
    admin = _invite_and_join(api, owner_a, "alice@acme.example", "admin")
    viewer = _invite_and_join(api, owner_a, "victor@acme.example", "viewer")
    assert admin.get(f"{API}/organizations/current/audit-log").status_code == 403
    assert viewer.get(f"{API}/organizations/current/audit-log").status_code == 403
    assert owner_a.get(f"{API}/organizations/current/audit-log").status_code == 200


# --- ownership transfer


def test_owner_can_transfer_ownership_and_steps_down_to_admin(
    api: ApiHarness, owner_a: TestClient
) -> None:
    alice = _invite_and_join(api, owner_a, "alice@acme.example", "admin")
    alice_id = _members(owner_a)["alice@acme.example"]["id"]

    resp = owner_a.post(
        f"{API}/organizations/current/transfer-ownership", json={"member_id": alice_id}
    )
    assert resp.status_code == 200, resp.text

    members = _members(alice)
    assert members["alice@acme.example"]["role"] == "owner"
    assert members["owner@acme.example"]["role"] == "admin"
    # The old owner lost owner-only access immediately.
    assert owner_a.get(f"{API}/organizations/current/audit-log").status_code == 403
    assert alice.get(f"{API}/organizations/current/audit-log").status_code == 200
    actions = [
        e["action"] for e in alice.get(f"{API}/organizations/current/audit-log").json()["items"]
    ]
    assert "organization.ownership_transferred" in actions


def test_transfer_ownership_rejects_self_and_existing_owners(
    api: ApiHarness, owner_a: TestClient
) -> None:
    self_id = _members(owner_a)["owner@acme.example"]["id"]
    assert (
        owner_a.post(
            f"{API}/organizations/current/transfer-ownership", json={"member_id": self_id}
        ).status_code
        == 400
    )

    alice = _invite_and_join(api, owner_a, "alice@acme.example", "admin")
    alice_id = _members(owner_a)["alice@acme.example"]["id"]
    owner_a.post(f"{API}/organizations/current/transfer-ownership", json={"member_id": alice_id})
    # owner_a is admin now; promote them back via the new owner, then try transferring
    # to someone who is already an owner.
    owner_a_member_id = _members(alice)["owner@acme.example"]["id"]
    alice.patch(f"{API}/organizations/current/members/{owner_a_member_id}", json={"role": "owner"})
    assert (
        alice.post(
            f"{API}/organizations/current/transfer-ownership", json={"member_id": owner_a_member_id}
        ).status_code
        == 409
    )


def test_admins_and_viewers_cannot_transfer_ownership(api: ApiHarness, owner_a: TestClient) -> None:
    admin = _invite_and_join(api, owner_a, "alice@acme.example", "admin")
    viewer = _invite_and_join(api, owner_a, "victor@acme.example", "viewer")
    victor_id = _members(owner_a)["victor@acme.example"]["id"]
    assert (
        admin.post(
            f"{API}/organizations/current/transfer-ownership", json={"member_id": victor_id}
        ).status_code
        == 403
    )
    assert (
        viewer.post(
            f"{API}/organizations/current/transfer-ownership", json={"member_id": victor_id}
        ).status_code
        == 403
    )


def test_cannot_transfer_ownership_to_a_member_of_another_organization(
    api: ApiHarness, owner_a: TestClient, owner_b: TestClient
) -> None:
    beta_owner_member_id = _members(owner_b)["owner@beta.example"]["id"]
    resp = owner_a.post(
        f"{API}/organizations/current/transfer-ownership", json={"member_id": beta_owner_member_id}
    )
    assert resp.status_code == 404
    assert _members(owner_b)["owner@beta.example"]["role"] == "owner"  # untouched
