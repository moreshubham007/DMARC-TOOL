from fastapi.testclient import TestClient

from app.api.v1 import health
from app.main import app

client = TestClient(app)


def test_liveness() -> None:
    resp = client.get("/api/v1/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_readiness_reports_failure_as_503(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(health, "_check_database", lambda: "error")
    monkeypatch.setattr(health, "_check_redis", lambda: "ok")
    resp = client.get("/api/v1/health/ready")
    assert resp.status_code == 503
    assert resp.json() == {"status": "error", "database": "error", "redis": "ok"}


def test_readiness_ok(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(health, "_check_database", lambda: "ok")
    monkeypatch.setattr(health, "_check_redis", lambda: "ok")
    resp = client.get("/api/v1/health/ready")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"
