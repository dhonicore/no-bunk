"""
NoBunk V2 — Health Endpoint Tests

The public health check is deliberately minimal: it must not disclose the
deployed commit SHA or any other deploy metadata to unauthenticated callers.
"""

from fastapi.testclient import TestClient

from app.main import app


def test_health_exposes_only_status(monkeypatch):
    """Health never leaks the deployed commit, even when Render injects it."""
    monkeypatch.setenv("RENDER_GIT_COMMIT", "abc123def456")
    from app.main import create_app

    client = TestClient(create_app())
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
    print("  OK  /api/health discloses no deploy metadata")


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
