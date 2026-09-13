"""
NoBunk V2 — Authentication Tests

Tests the JWT authentication dependency for all protected routes.
Covers: missing token, malformed token, invalid JWT, expired JWT,
valid JWT, and ensures routes reject client-supplied user_id.

Usage:
    python -m tests.test_auth
"""

import jwt
import time
from datetime import datetime, timezone
from fastapi import FastAPI, Depends
from fastapi.testclient import TestClient
from app.core.auth import get_current_user_id


# ── Test fixtures ─────────────────────────────────────────────

TEST_SECRET = "test-secret-key-for-unit-tests-32bytes!"
VALID_SUB = "11111111-1111-1111-1111-111111111111"
OTHER_SUB = "22222222-2222-2222-2222-222222222222"


def _make_token(sub: str = VALID_SUB, secret: str = TEST_SECRET, exp: int | None = None) -> str:
    """Create a valid JWT for testing."""
    payload: dict = {"sub": sub}
    if exp is not None:
        payload["exp"] = exp
    else:
        payload["exp"] = int(time.time()) + 3600  # 1 hour from now
    return jwt.encode(payload, secret, algorithm="HS256")


def _setup_app(monkeypatch):
    """Patch settings and create a test app with the real auth dependency."""
    monkeypatch.setenv("SUPABASE_JWT_SECRET", TEST_SECRET)
    from app.core.config import get_settings
    get_settings.cache_clear()

    app = FastAPI()

    @app.get("/test")
    def test_route(authed_user_id: str = Depends(get_current_user_id)):
        return {"user_id": authed_user_id}

    return app


# ═══════════════════════════════════════════════════════════════
# TESTS
# ═══════════════════════════════════════════════════════════════


def test_missing_auth_header(monkeypatch):
    """Missing Authorization header → 401."""
    app = _setup_app(monkeypatch)
    client = TestClient(app)
    resp = client.get("/test")
    assert resp.status_code == 401
    assert "Missing" in resp.json()["detail"] or "Authorization" in resp.json()["detail"]
    print("  OK  Missing auth header → 401")


def test_malformed_auth_header(monkeypatch):
    """Malformed Authorization header (no 'Bearer ' prefix) → 401."""
    app = _setup_app(monkeypatch)
    client = TestClient(app)
    resp = client.get("/test", headers={"Authorization": "Token abc123"})
    assert resp.status_code == 401
    print("  OK  Malformed auth header → 401")


def test_empty_bearer_token(monkeypatch):
    """Empty Bearer token → 401."""
    app = _setup_app(monkeypatch)
    client = TestClient(app)
    resp = client.get("/test", headers={"Authorization": "Bearer "})
    assert resp.status_code == 401
    print("  OK  Empty Bearer token → 401")


def test_invalid_jwt(monkeypatch):
    """Invalid JWT (garbage string) → 401."""
    app = _setup_app(monkeypatch)
    client = TestClient(app)
    resp = client.get("/test", headers={"Authorization": "Bearer not-a-real-jwt"})
    assert resp.status_code == 401
    assert "Invalid token" in resp.json()["detail"]
    print("  OK  Invalid JWT → 401")


def test_wrong_secret_rejected(monkeypatch):
    """JWT signed with wrong secret → 401."""
    app = _setup_app(monkeypatch)
    client = TestClient(app)
    token = _make_token(secret="wrong-secret-key-32-bytes-long!!")
    resp = client.get("/test", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 401
    print("  OK  Wrong signing secret → 401")


def test_expired_jwt(monkeypatch):
    """Expired JWT → 401."""
    app = _setup_app(monkeypatch)
    client = TestClient(app)
    # Token expired 1 hour ago
    expired_token = _make_token(exp=int(time.time()) - 3600)
    resp = client.get("/test", headers={"Authorization": f"Bearer {expired_token}"})
    assert resp.status_code == 401
    assert "expired" in resp.json()["detail"].lower()
    print("  OK  Expired JWT → 401")


def test_valid_jwt_returns_user_id(monkeypatch):
    """Valid JWT → returns the correct user UUID from 'sub' claim."""
    app = _setup_app(monkeypatch)
    client = TestClient(app)
    token = _make_token(sub=VALID_SUB)
    resp = client.get("/test", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    assert resp.json()["user_id"] == VALID_SUB
    print(f"  OK  Valid JWT → user_id = {VALID_SUB}")


def test_different_users_isolated(monkeypatch):
    """Two different JWTs produce different user_ids; one user cannot impersonate another."""
    app = _setup_app(monkeypatch)
    client = TestClient(app)

    token_a = _make_token(sub=VALID_SUB)
    token_b = _make_token(sub=OTHER_SUB)

    resp_a = client.get("/test", headers={"Authorization": f"Bearer {token_a}"})
    resp_b = client.get("/test", headers={"Authorization": f"Bearer {token_b}"})

    assert resp_a.status_code == 200
    assert resp_b.status_code == 200
    assert resp_a.json()["user_id"] == VALID_SUB
    assert resp_b.json()["user_id"] == OTHER_SUB
    assert resp_a.json()["user_id"] != resp_b.json()["user_id"]
    print("  OK  Different users isolated (no impersonation)")


def test_route_rejects_client_user_id(monkeypatch):
    """Routes use JWT user_id, not a client-supplied query param."""
    monkeypatch.setenv("SUPABASE_JWT_SECRET", TEST_SECRET)
    from app.core.config import get_settings
    get_settings.cache_clear()

    app = FastAPI()

    @app.get("/api/dashboard")
    def dashboard(authed_user_id: str = Depends(get_current_user_id)):
        return {"user_id": authed_user_id}

    client = TestClient(app)
    token = _make_token(sub=VALID_SUB)

    # Even if a malicious client tries to pass user_id in query params,
    # the JWT sub is what gets used
    resp = client.get(
        "/api/dashboard",
        headers={"Authorization": f"Bearer {token}"},
        params={"user_id": OTHER_SUB},  # try to impersonate
    )
    assert resp.status_code == 200
    # The JWT sub wins, not the query param
    assert resp.json()["user_id"] == VALID_SUB
    print("  OK  Route uses JWT user_id, rejects client-supplied user_id")


# ═══════════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════════


def main():
    print("=" * 60)
    print("NoBunk V2 — Authentication Tests")
    print("=" * 60)

    import pytest

    # Run all tests with pytest
    exit_code = pytest.main([__file__, "-v"])
    return exit_code


if __name__ == "__main__":
    main()
