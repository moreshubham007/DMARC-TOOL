"""Phase 3 domain endpoints through the HTTP API (real PostgreSQL, fake DNS)."""

import pytest
from fastapi.testclient import TestClient

from app.services.dns.resolver import LookupStatus, TxtLookup
from tests.conftest import ApiHarness

pytestmark = pytest.mark.integration

API = "/api/v1"


def _join(api: ApiHarness, owner: TestClient, email: str, role: str) -> TestClient:
    owner.post(f"{API}/organizations/current/invitations", json={"email": email, "role": role})
    token = api.mailer.token_for(email)
    client = api.signup(email, organization=f"{email.split('@')[0]} org")
    assert client.post(f"{API}/invitations/accept", json={"token": token}).status_code == 200
    return client


def _publish(api: ApiHarness, domain: str, address: str, policy: str = "reject") -> None:
    reporting = "reports.example-saas.com"  # REPORTING_DOMAIN default
    api.resolver.set(f"_dmarc.{domain}", f"v=DMARC1; p={policy}; rua=mailto:{address}")
    api.resolver.set(f"{domain}._report._dmarc.{reporting}", "v=DMARC1")


@pytest.fixture
def owner(api: ApiHarness) -> TestClient:
    return api.signup("owner@acme.example", "Acme")


def _add(client: TestClient, domain: str = "Acme.Example") -> dict:  # type: ignore[type-arg]
    resp = client.post(f"{API}/domains", json={"domain": domain})
    assert resp.status_code == 201, resp.text
    return resp.json()  # type: ignore[no-any-return]


def test_add_domain_discovers_dns_and_returns_setup(api: ApiHarness, owner: TestClient) -> None:
    api.resolver.set("_dmarc.acme.example", "v=DMARC1; p=quarantine; rua=mailto:sec@acme.example")
    body = _add(owner)

    domain, setup = body["domain"], body["setup"]
    assert domain["domain_name"] == "acme.example"
    assert (domain["status"], domain["dmarc_policy"]) == ("pending", "quarantine")
    assert "_dmarc.acme.example" in api.resolver.queried

    address = setup["reporting_address"]
    assert address.startswith("reports+") and address.endswith("@reports.example-saas.com")
    assert setup["dmarc_status"] == "valid" and setup["dns_record_detected"] is False
    # Suggestion keeps policy and the customer's own rua, and adds ours.
    assert setup["dmarc_record"]["value"] == (
        f"v=DMARC1; p=quarantine; rua=mailto:sec@acme.example,mailto:{address}"
    )
    assert setup["dmarc_record"]["publisher"] == "customer"
    assert setup["authorization_record"]["publisher"] == "platform"
    assert "token_hash" not in str(body) and "organization_id" not in str(body)

    listed = owner.get(f"{API}/domains").json()
    assert [d["domain_name"] for d in listed] == ["acme.example"]
    assert owner.get(f"{API}/domains/{domain['id']}").json()["domain_name"] == "acme.example"


def test_dns_check_verifies_domain(api: ApiHarness, owner: TestClient) -> None:
    body = _add(owner)
    domain_id, address = body["domain"]["id"], body["setup"]["reporting_address"]
    _publish(api, "acme.example", address)

    setup = owner.post(f"{API}/domains/{domain_id}/dns-check").json()
    assert setup["verified"] is True and setup["dns_record_detected"] is True
    assert setup["reports_received"] is False  # DNS detected != reports received
    assert owner.get(f"{API}/domains/{domain_id}").json()["status"] == "active"

    history = owner.get(f"{API}/domains/{domain_id}/dns-checks").json()
    assert len(history) == 4  # two checks (add + manual), two record types each
    assert {h["check_type"] for h in history} == {"dmarc", "report_authorization"}


def test_transient_dns_failure_is_reported_not_fatal(api: ApiHarness, owner: TestClient) -> None:
    api.resolver.answers["_dmarc.acme.example"] = TxtLookup(LookupStatus.TIMEOUT)
    body = _add(owner)  # the domain is still created
    assert body["setup"]["dmarc_status"] == "timeout"
    assert body["setup"]["dmarc_record"]["value"] is None  # no unsafe suggestion


def test_rotation_issues_new_address_and_requires_reverification(
    api: ApiHarness, owner: TestClient
) -> None:
    body = _add(owner)
    domain_id, old = body["domain"]["id"], body["setup"]["reporting_address"]
    _publish(api, "acme.example", old)
    owner.post(f"{API}/domains/{domain_id}/dns-check")

    rotated = owner.post(f"{API}/domains/{domain_id}/reporting-endpoint/rotate").json()
    assert rotated["reporting_address"] != old
    assert rotated["verified"] is False
    assert (
        owner.get(f"{API}/domains/{domain_id}/reporting-setup").json()["reporting_address"]
        == (rotated["reporting_address"])
    )


def test_disable_keeps_history_and_blocks_rotation(owner: TestClient) -> None:
    domain_id = _add(owner)["domain"]["id"]
    assert owner.delete(f"{API}/domains/{domain_id}").status_code == 204
    assert owner.get(f"{API}/domains/{domain_id}").json()["status"] == "disabled"
    assert len(owner.get(f"{API}/domains/{domain_id}/dns-checks").json()) == 2  # kept
    assert owner.post(f"{API}/domains/{domain_id}/reporting-endpoint/rotate").status_code == 409


def test_invalid_and_duplicate_domains(owner: TestClient) -> None:
    assert owner.post(f"{API}/domains", json={"domain": "https://acme.example"}).status_code == 400
    _add(owner)
    assert owner.post(f"{API}/domains", json={"domain": "ACME.example."}).status_code == 409


def test_role_permissions(api: ApiHarness, owner: TestClient) -> None:
    domain_id = _add(owner)["domain"]["id"]
    analyst = _join(api, owner, "ana@acme.example", "analyst")
    viewer = _join(api, owner, "vic@acme.example", "viewer")
    admin = _join(api, owner, "adam@acme.example", "admin")

    for client in (analyst, viewer):
        assert client.get(f"{API}/domains").status_code == 200
        assert client.get(f"{API}/domains/{domain_id}/reporting-setup").status_code == 200
        assert client.post(f"{API}/domains", json={"domain": "new.example"}).status_code == 403
        assert client.delete(f"{API}/domains/{domain_id}").status_code == 403
        assert (
            client.post(f"{API}/domains/{domain_id}/reporting-endpoint/rotate").status_code == 403
        )
    assert analyst.post(f"{API}/domains/{domain_id}/dns-check").status_code == 200
    assert viewer.post(f"{API}/domains/{domain_id}/dns-check").status_code == 403
    assert admin.post(f"{API}/domains", json={"domain": "new.example"}).status_code == 201


def test_other_tenant_cannot_see_or_touch_domain(api: ApiHarness, owner: TestClient) -> None:
    domain_id = _add(owner)["domain"]["id"]
    other = api.signup("owner@beta.example", "Beta")
    queried_before = len(api.resolver.queried)

    assert other.get(f"{API}/domains").json() == []
    for method, path in [
        ("GET", f"/domains/{domain_id}"),
        ("GET", f"/domains/{domain_id}/dns-checks"),
        ("GET", f"/domains/{domain_id}/reporting-setup"),
        ("POST", f"/domains/{domain_id}/dns-check"),
        ("POST", f"/domains/{domain_id}/reporting-endpoint/rotate"),
        ("DELETE", f"/domains/{domain_id}"),
    ]:
        assert other.request(method, f"{API}{path}").status_code == 404, path
    assert len(api.resolver.queried) == queried_before  # no DNS work for the other tenant
    assert owner.get(f"{API}/domains/{domain_id}").json()["status"] == "pending"  # untouched

    # The same domain name may be added independently by another organization.
    assert other.post(f"{API}/domains", json={"domain": "acme.example"}).status_code == 201


def test_manual_dns_check_is_rate_limited(owner: TestClient) -> None:
    domain_id = _add(owner)["domain"]["id"]
    statuses = [owner.post(f"{API}/domains/{domain_id}/dns-check").status_code for _ in range(11)]
    assert statuses == [200] * 10 + [429]


def test_unverified_users_cannot_use_domains(api: ApiHarness) -> None:
    client = api.signup("new@acme.example", verify=False)
    assert client.get(f"{API}/domains").status_code == 403
    assert client.post(f"{API}/domains", json={"domain": "acme.example"}).status_code == 403
