"""Distributed rate-limit backend, fail-closed storage and per-user keying."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.auth import reset_jwks_cache
from app.core.config import Settings, get_settings
from app.core.ratelimit import RateLimitMiddleware, RedisBackend
from tests.jwt_helpers import JWKSKeyServer


class _FakeRedis:
    def __init__(self, *, fail=False):
        self.fail = fail
        self.evals: list[tuple] = []

    def eval(self, script, numkeys, key, *args):
        if self.fail:
            raise RuntimeError("redis unavailable")
        self.evals.append((key, args))
        return [1, 0, 1]


class _CountingRedis:
    """Minimal stateful stand-in for the Lua sliding window."""

    def __init__(self):
        self.counts: dict[str, int] = {}
        self.keys: list[str] = []

    def eval(self, script, numkeys, key, *args):
        limit = int(args[2])
        count = self.counts.get(key, 0)
        self.keys.append(key)
        if count >= limit:
            return [0, 1, count]
        self.counts[key] = count + 1
        return [1, limit - count - 1, count + 1]


def _app(settings):
    app = FastAPI()
    app.add_middleware(RateLimitMiddleware, settings=settings)

    @app.get("/api/ping")
    def ping():
        return {"ok": True}

    return TestClient(app)


def test_redis_backend_uses_atomic_sliding_window(monkeypatch):
    fake = _FakeRedis()
    monkeypatch.setattr("redis.Redis.from_url", lambda *a, **k: fake)
    backend = RedisBackend("redis://unused:6379/0", 0.2, "test:rl:")
    allowed, remaining = backend.allow("ip:1.2.3.4", 10, 100.0)

    assert allowed is True
    assert remaining == 0
    key, args = fake.evals[0]
    assert key == "test:rl:ip:1.2.3.4"
    assert args[1] == 60_000  # window in ms
    assert args[2] == 10  # configured limit


def test_redis_storage_failure_fails_closed(monkeypatch):
    fake = _FakeRedis(fail=True)
    monkeypatch.setattr("redis.Redis.from_url", lambda *a, **k: fake)
    client = _app(Settings(
        rate_limit_in_tests=True,
        rate_limit_per_minute=2,
        rate_limit_redis_url="redis://unused:6379/0",
    ))

    response = client.get("/api/ping")
    assert response.status_code == 503
    assert response.headers["Retry-After"].isdigit()
    assert response.headers["X-Content-Type-Options"] == "nosniff"


def test_verified_users_get_independent_buckets(monkeypatch):
    with JWKSKeyServer() as server:
        monkeypatch.setenv("SUPABASE_URL", server.base_url)
        monkeypatch.setattr("redis.Redis.from_url", lambda *a, **k: _CountingRedis())
        get_settings.cache_clear()
        reset_jwks_cache()
        try:
            client = _app(Settings(
                rate_limit_in_tests=True,
                rate_limit_per_minute=2,
                rate_limit_redis_url="redis://unused:6379/0",
            ))
            token_a = server.token("11111111-1111-1111-1111-111111111111")
            token_b = server.token("22222222-2222-2222-2222-222222222222")
            for token in (token_a, token_b):
                headers = {"Authorization": f"Bearer {token}"}
                assert client.get("/api/ping", headers=headers).status_code == 200
                assert client.get("/api/ping", headers=headers).status_code == 200
                assert client.get("/api/ping", headers=headers).status_code == 429
        finally:
            get_settings.cache_clear()
            reset_jwks_cache()


def test_forged_token_cannot_select_its_own_bucket(monkeypatch):
    """An invalid token falls back to the IP bucket, never to a spoofed sub."""
    with JWKSKeyServer() as server:
        monkeypatch.setenv("SUPABASE_URL", server.base_url)
        monkeypatch.setattr("redis.Redis.from_url", lambda *a, **k: _CountingRedis())
        get_settings.cache_clear()
        reset_jwks_cache()
        try:
            client = _app(Settings(
                rate_limit_in_tests=True,
                rate_limit_per_minute=2,
                rate_limit_redis_url="redis://unused:6379/0",
            ))
            headers = {"Authorization": "Bearer eyJ.not.a.real.token"}
            statuses = [client.get("/api/ping", headers=headers).status_code for _ in range(3)]
            assert statuses == [200, 200, 429]
        finally:
            get_settings.cache_clear()
            reset_jwks_cache()


def test_per_user_keying_can_be_disabled(monkeypatch):
    with JWKSKeyServer() as server:
        monkeypatch.setenv("SUPABASE_URL", server.base_url)
        get_settings.cache_clear()
        reset_jwks_cache()
        try:
            client = _app(Settings(
                rate_limit_in_tests=True,
                rate_limit_per_minute=2,
                rate_limit_per_user=False,
            ))
            headers = {"Authorization": f"Bearer {server.token('user-a')}"}
            assert client.get("/api/ping", headers=headers).status_code == 200
            assert client.get("/api/ping", headers=headers).status_code == 200
            assert client.get("/api/ping", headers=headers).status_code == 429
        finally:
            get_settings.cache_clear()
            reset_jwks_cache()
