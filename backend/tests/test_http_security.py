"""Rate limiting and HTTP hardening tests."""

from __future__ import annotations

from time import time_ns

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.ratelimit import RateLimitMiddleware
from app.main import create_app, app as default_app


def _client(**overrides) -> TestClient:
    settings = Settings(
        rate_limit_per_minute=2,
        rate_limit_expensive_per_minute=1,
        rate_limit_in_tests=True,
        **overrides,
    )
    app = FastAPI()
    app.add_middleware(RateLimitMiddleware, settings=settings)

    @app.get("/api/ping")
    def ping():
        return {"ok": True}

    @app.get("/api/attendance/baseline")
    def baseline():
        return {"ok": True}

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    return TestClient(app)


def test_throttles_after_limit():
    client = _client()
    assert client.get("/api/ping").status_code == 200
    assert client.get("/api/ping").status_code == 200
    limited = client.get("/api/ping")
    assert limited.status_code == 429
    assert limited.headers["Retry-After"].isdigit()
    assert limited.headers["X-RateLimit-Remaining"] == "0"
    assert limited.headers["X-Content-Type-Options"] == "nosniff"
    assert "Too many requests" in limited.json()["detail"]


def test_health_is_exempt():
    client = _client()
    for _ in range(5):
        assert client.get("/api/health").status_code == 200


def test_api_responses_are_not_cacheable():
    client = TestClient(default_app)
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == "no-store"
    assert resp.headers["pragma"] == "no-cache"
    assert "Authorization" in resp.headers["vary"]


def test_expensive_endpoint_has_stricter_limit():
    client = _client()
    assert client.get("/api/attendance/baseline").status_code == 200
    assert client.get("/api/attendance/baseline").status_code == 429
    assert client.get("/api/ping").status_code == 200


def test_proxy_headers_ignored_unless_trusted():
    client = _client()
    for _ in range(3):
        res = client.get("/api/ping", headers={"X-Forwarded-For": "1.2.3.4"})
    assert res.status_code == 429


def test_trusted_proxy_separates_clients():
    client = _client(trust_proxy_headers=True)
    for ip in ("1.2.3.4", "5.6.7.8"):
        for _ in range(2):
            assert client.get("/api/ping", headers={"X-Forwarded-For": ip}).status_code == 200
    assert client.get("/api/ping", headers={"X-Forwarded-For": "1.2.3.4"}).status_code == 429


def test_trusted_proxy_ignores_client_controlled_leftmost_hop():
    client = _client(trust_proxy_headers=True)
    for _ in range(3):
        # Attacker rotates the first hop; the trusted edge appends 9.9.9.9.
        res = client.get(
            "/api/ping", headers={"X-Forwarded-For": f"{time_ns()}.1.2.3, 9.9.9.9"}
        )
    assert res.status_code == 429


def test_can_be_disabled():
    client = _client(rate_limit_enabled=False)
    for _ in range(5):
        assert client.get("/api/ping").status_code == 200


def test_security_headers_present():
    res = TestClient(default_app).get("/api/health")
    assert res.headers["X-Content-Type-Options"] == "nosniff"
    assert res.headers["X-Frame-Options"] == "DENY"
    assert res.headers["Referrer-Policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in res.headers["Content-Security-Policy"]


def test_docs_disabled_in_production(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    from app.core.config import get_settings

    get_settings.cache_clear()
    try:
        production_app = create_app()
        paths = {getattr(r, "path", None) for r in production_app.routes}
        assert "/docs" not in paths
        assert "/openapi.json" not in paths
        assert "/redoc" not in paths
    finally:
        get_settings.cache_clear()
