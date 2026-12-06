"""Updates a platform admin posts to users, and their acknowledgements."""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database.models import AuditLog, User
from tests.conftest import ApiHarness

pytestmark = pytest.mark.integration

API = "/api/v1"


def _promote(api: ApiHarness, email: str) -> None:
    with api.sessions() as db:
        db.scalars(select(User).where(User.email == email)).one().is_platform_admin = True
        db.commit()


@pytest.fixture
def admin(api: ApiHarness) -> TestClient:
    client = api.signup("root@platform.example", "Root")
    _promote(api, "root@platform.example")
    return client


@pytest.fixture
def user(api: ApiHarness) -> TestClient:
    return api.signup("owner@acme.example", "Acme")


def _post(admin: TestClient, **over: object) -> dict:  # type: ignore[type-arg]
    body = {
        "title": "Maintenance on Saturday",
        "body": "Down 02:00-03:00 UTC.",
        "kind": "maintenance",
    }
    resp = admin.post(f"{API}/platform/announcements", json=body | over)
    assert resp.status_code == 201, resp.text
    return resp.json()  # type: ignore[no-any-return]


def _unacknowledged(client: TestClient) -> int:
    return client.get(f"{API}/auth/me").json()["unacknowledged_updates"]  # type: ignore[no-any-return]


def test_only_platform_admins_post_updates(api: ApiHarness, user: TestClient) -> None:
    some_id = uuid.uuid4()
    for method, path in [
        ("GET", "/platform/announcements"),
        ("POST", "/platform/announcements"),
        ("PATCH", f"/platform/announcements/{some_id}"),
        ("DELETE", f"/platform/announcements/{some_id}"),
        ("GET", f"/platform/announcements/{some_id}/audience"),
    ]:
        assert user.request(method, f"{API}{path}", json={}).status_code == 403
    assert api.client().get(f"{API}/announcements").status_code == 401


def test_user_sees_and_acknowledges_an_update(
    api: ApiHarness, admin: TestClient, user: TestClient
) -> None:
    posted = _post(admin)
    # Everyone with a verified account when it was posted: the admin and the user.
    assert (posted["acknowledged_count"], posted["audience_count"]) == (0, 2)

    [seen] = user.get(f"{API}/announcements").json()
    assert (seen["title"], seen["kind"], seen["acknowledged_at"]) == (
        "Maintenance on Saturday",
        "maintenance",
        None,
    )
    assert _unacknowledged(user) == 1

    first = user.post(f"{API}/announcements/{posted['id']}/acknowledge")
    assert first.status_code == 200 and first.json()["acknowledged_at"] is not None
    again = user.post(f"{API}/announcements/{posted['id']}/acknowledge").json()
    assert again["acknowledged_at"] == first.json()["acknowledged_at"]  # the first time stands
    assert _unacknowledged(user) == 0
    assert _unacknowledged(admin) == 1  # acknowledging is per user

    [row] = admin.get(f"{API}/platform/announcements").json()
    assert (row["acknowledged_count"], row["audience_count"]) == (1, 2)
    audience = admin.get(f"{API}/platform/announcements/{posted['id']}/audience").json()
    assert {(m["email"], m["acknowledged_at"] is not None) for m in audience} == {
        ("owner@acme.example", True),
        ("root@platform.example", False),
    }
    with api.sessions() as db:
        actions = set(db.scalars(select(AuditLog.action)))
    assert "platform.announcement_created" in actions


def test_newest_update_comes_first(admin: TestClient, user: TestClient) -> None:
    _post(admin, title="Older")
    _post(admin, title="Newer", kind="feature")
    assert [a["title"] for a in user.get(f"{API}/announcements").json()] == ["Newer", "Older"]
    assert _unacknowledged(user) == 2


def test_users_who_join_later_do_not_inherit_old_updates(
    api: ApiHarness, admin: TestClient, user: TestClient
) -> None:
    posted = _post(admin)
    late = api.signup("late@beta.example", "Beta")
    assert late.get(f"{API}/announcements").json() == []
    assert _unacknowledged(late) == 0
    assert late.post(f"{API}/announcements/{posted['id']}/acknowledge").status_code == 404
    [row] = admin.get(f"{API}/platform/announcements").json()
    assert row["audience_count"] == 2  # still the admin and the first user


def test_suspended_users_leave_the_counts(
    api: ApiHarness, admin: TestClient, user: TestClient
) -> None:
    posted = _post(admin)
    user.post(f"{API}/announcements/{posted['id']}/acknowledge")
    with api.sessions() as db:
        db.scalars(select(User).where(User.email == "owner@acme.example")).one().is_active = False
        db.commit()
    [row] = admin.get(f"{API}/platform/announcements").json()
    assert (row["acknowledged_count"], row["audience_count"]) == (0, 1)


def test_edit_keeps_acknowledgements_and_delete_removes_the_update(
    admin: TestClient, user: TestClient
) -> None:
    posted = _post(admin)
    user.post(f"{API}/announcements/{posted['id']}/acknowledge")

    resp = admin.patch(
        f"{API}/platform/announcements/{posted['id']}",
        json={"title": "Maintenance moved to Sunday", "kind": "incident"},
    )
    assert resp.status_code == 200, resp.text
    edited = resp.json()
    assert (edited["title"], edited["kind"], edited["body"]) == (
        "Maintenance moved to Sunday",
        "incident",
        "Down 02:00-03:00 UTC.",
    )
    assert edited["acknowledged_count"] == 1

    blank = admin.patch(f"{API}/platform/announcements/{posted['id']}", json={"title": "   "})
    assert blank.status_code == 400 and "title" in blank.json()["detail"]

    path = f"{API}/platform/announcements/{posted['id']}"
    assert admin.delete(path).status_code == 204
    assert user.get(f"{API}/announcements").json() == []
    assert admin.delete(path).status_code == 404
    assert user.post(f"{API}/announcements/{posted['id']}/acknowledge").status_code == 404


def test_update_needs_a_title_and_message(admin: TestClient) -> None:
    assert admin.post(f"{API}/platform/announcements", json={"title": "Hi"}).status_code == 422
    resp = admin.post(f"{API}/platform/announcements", json={"title": "Hi", "body": "  \n "})
    assert resp.status_code == 400 and "message" in resp.json()["detail"]
    bad_kind = {"title": "Hi", "body": "There", "kind": "gossip"}
    assert admin.post(f"{API}/platform/announcements", json=bad_kind).status_code == 422
