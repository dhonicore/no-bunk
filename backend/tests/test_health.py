"""
NoBunk V2 — Health Endpoint Tests

/api/health must always identify the exact commit serving traffic
(via Render's auto-injected RENDER_GIT_COMMIT), so "which commit is
deployed?" is answerable without dashboard access.
"""

from fastapi.testclient import TestClient

from app.main import app


def test_health_reports_status_version_and_commit(monkeypatch):
    """Health returns status, version, and the deployed commit SHA."""
    monkeypatch.setenv("RENDER_GIT_COMMIT", "abc123def456")
    # create_app() reads env at call time; the module-level app was built
    # at import — rebuild via create_app for env isolation.
    from app.main import create_app

    client = TestClient(create_app())
    resp = client.get("/api/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["version"] == "2.0.0"
    assert body["commit"] == "abc123def456"
    print("  OK  /api/health reports deployed commit")


def test_health_commit_defaults_to_local(monkeypatch):
    """Without RENDER_GIT_COMMIT (local dev), commit is 'local'."""
    monkeypatch.delenv("RENDER_GIT_COMMIT", raising=False)
    from app.main import create_app

    client = TestClient(create_app())
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json()["commit"] == "local"
    print("  OK  /api/health commit defaults to 'local'")


def test_users_me_route_registered():
    """GET /api/users/me is registered (matches → 401 without token, never 404)."""
    client = TestClient(app)
    resp = client.get("/api/users/me")
    assert resp.status_code == 401, f"Expected 401 (route match), got {resp.status_code}"
    print("  OK  /api/users/me registered")


def test_scheduled_counts_route_registered():
    """GET /api/onboarding/scheduled-counts is registered (401 without token, never 404)."""
    client = TestClient(app)
    resp = client.get("/api/onboarding/scheduled-counts?section=A&batch=A3")
    assert resp.status_code == 401, f"Expected 401 (route match), got {resp.status_code}"
    print("  OK  /api/onboarding/scheduled-counts registered")


def test_forecast_routes_registered():
    """Forecast endpoints are registered (401 without token, never 404)."""
    client = TestClient(app)
    for path in ("/api/forecast/semester", "/api/forecast/today?target_date=2026-09-29"):
        resp = client.get(path)
        assert resp.status_code == 401, f"{path}: expected 401, got {resp.status_code}"
    print("  OK  /api/forecast/semester + /api/forecast/today registered")


def test_timetable_week_route_registered():
    """GET /api/timetable/week is registered (401 without token, never 404)."""
    client = TestClient(app)
    resp = client.get("/api/timetable/week")
    assert resp.status_code == 401, f"Expected 401 (route match), got {resp.status_code}"
    print("  OK  /api/timetable/week registered")
