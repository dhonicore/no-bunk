"""
NoBunk V2 — Authentication Tests

Exercises the real ES256/JWKS verification path (no legacy HS256 fallback):
missing/malformed tokens, forged signatures, wrong algorithms, expired
tokens, invalid claims, and verified-claims plumbing for provisioning.

Usage:
    python -m pytest tests/test_auth.py -v
"""

import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient

from app.core.auth import get_auth_claims, get_current_user_id
from tests.jwt_helpers import AUDIENCE, JWKSKeyServer

VALID_SUB = "11111111-1111-1111-1111-111111111111"
OTHER_SUB = "22222222-2222-2222-2222-222222222222"
TEST_SECRET = "test-only-secret-not-used-by-the-app"


@pytest.fixture
def auth_env(monkeypatch):
    """A live JWKS server plus an app using the real auth dependency."""
    from app.core.auth import reset_jwks_cache
    from app.core.config import get_settings

    reset_jwks_cache()
    with JWKSKeyServer() as server:
        monkeypatch.setenv("SUPABASE_URL", server.base_url)
        monkeypatch.delenv("SUPABASE_JWT_SECRET", raising=False)
        get_settings.cache_clear()

        app = FastAPI()

        @app.get("/test")
        def test_route(authed_user_id: str = Depends(get_current_user_id)):
            return {"user_id": authed_user_id}

        @app.get("/claims")
        def claims_route(request: Request, authed_user_id: str = Depends(get_current_user_id)):
            return {"user_id": authed_user_id, "claims": get_auth_claims(request)}

        @app.get("/unverified-claims")
        def unverified_claims_route(request: Request):
            # Simulates a future route that forgot the auth dependency:
            # no verified claims may be synthesized from the raw token.
            request.state.access_token = server.token(VALID_SUB)
            return {"claims": get_auth_claims(request)}

        yield server, TestClient(app)

    get_settings.cache_clear()
    reset_jwks_cache()


def _get(client, token=None, path="/test"):
    headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
    return client.get(path, headers=headers)


# ── Header handling ─────────────────────────────────────────────


def test_missing_auth_header(auth_env):
    _, client = auth_env
    resp = _get(client)
    assert resp.status_code == 401
    assert "Authorization" in resp.json()["detail"]


def test_malformed_auth_header(auth_env):
    _, client = auth_env
    assert client.get("/test", headers={"Authorization": "Token abc"}).status_code == 401


def test_empty_bearer_token(auth_env):
    _, client = auth_env
    assert client.get("/test", headers={"Authorization": "Bearer "}).status_code == 401


def test_invalid_jwt(auth_env):
    _, client = auth_env
    resp = _get(client, "not-a-real-jwt")
    assert resp.status_code == 401
    assert "Invalid token" in resp.json()["detail"]


# ── Signature / algorithm ───────────────────────────────────────


def test_valid_es256_token_returns_user_id(auth_env):
    server, client = auth_env
    resp = _get(client, server.token(VALID_SUB))
    assert resp.status_code == 200, resp.text
    assert resp.json()["user_id"] == VALID_SUB


def test_different_users_isolated(auth_env):
    server, client = auth_env
    a = _get(client, server.token(VALID_SUB)).json()["user_id"]
    b = _get(client, server.token(OTHER_SUB)).json()["user_id"]
    assert a == VALID_SUB and b == OTHER_SUB and a != b


def test_forged_token_signed_by_rogue_key_rejected(auth_env):
    """Same kid, different private key → 401 (signature must actually verify)."""
    _, client = auth_env
    rogue = ec.generate_private_key(ec.SECP256R1())
    token = jwt.encode(
        {
            "sub": VALID_SUB,
            "role": "authenticated",
            "iss": "http://127.0.0.1:1/auth/v1",
            "aud": AUDIENCE,
            "exp": int(time.time()) + 3600,
        },
        rogue,
        algorithm="ES256",
        headers={"kid": "test-es256-kid"},
    )
    assert _get(client, token).status_code == 401


def test_hs256_token_always_rejected_even_if_secret_is_configured(auth_env, monkeypatch):
    """The removed legacy path cannot be resurrected by setting the old env var."""
    server, client = auth_env
    monkeypatch.setenv("SUPABASE_JWT_SECRET", TEST_SECRET)
    from app.core.config import get_settings
    get_settings.cache_clear()

    token = jwt.encode(
        {
            "sub": VALID_SUB,
            "iss": server.issuer,
            "aud": AUDIENCE,
            "exp": int(time.time()) + 3600,
        },
        TEST_SECRET,
        algorithm="HS256",
    )
    resp = _get(client, token)
    assert resp.status_code == 401
    assert "Invalid token" in resp.json()["detail"]


def test_alg_none_rejected(auth_env):
    _, client = auth_env
    unsigned = jwt.encode(
        {"sub": VALID_SUB, "iss": "x", "aud": AUDIENCE, "exp": int(time.time()) + 3600},
        key="",
        algorithm="none",
    )
    assert _get(client, unsigned).status_code == 401


def test_es256_without_kid_rejected(auth_env):
    server, client = auth_env
    payload = {
        "sub": VALID_SUB, "iss": server.issuer, "aud": AUDIENCE,
        "exp": int(time.time()) + 3600,
    }
    token = jwt.encode(
        payload, server._private_key, algorithm="ES256", headers={}
    )
    assert _get(client, token).status_code == 401


def test_es256_unknown_kid_rejected(auth_env):
    server, client = auth_env
    assert _get(client, server.token(VALID_SUB, kid="unknown-kid")).status_code == 401


def test_es256_jwks_unreachable_fail_closed(auth_env, monkeypatch):
    server, client = auth_env
    token = server.token(VALID_SUB)
    monkeypatch.setenv("SUPABASE_URL", "https://jwks-fallback-test.invalid")
    from app.core.config import get_settings
    get_settings.cache_clear()
    resp = _get(client, token)
    assert resp.status_code == 401


def test_jwks_lookup_crash_never_500s(auth_env, monkeypatch):
    import app.core.auth as auth_mod

    server, client = auth_env
    token = server.token(VALID_SUB)

    def boom(url):
        raise TypeError("__init__() got an unexpected keyword argument 'timeout'")

    monkeypatch.setattr(auth_mod, "_get_jwks_client", boom)
    # Build a fresh client with raise_server_exceptions=False so a 500
    # surfaces as a response instead of an exception.
    app = FastAPI()

    @app.get("/test")
    def route(user_id: str = Depends(get_current_user_id)):
        return {"user_id": user_id}

    resp = TestClient(app, raise_server_exceptions=False).get(
        "/test", headers={"Authorization": f"Bearer {token}"}
    )
    assert resp.status_code == 401


# ── Claims ───────────────────────────────────────────────────────


def test_expired_token_rejected(auth_env):
    server, client = auth_env
    resp = _get(client, server.token(VALID_SUB, exp=int(time.time()) - 3600))
    assert resp.status_code == 401
    assert "expired" in resp.json()["detail"].lower()


def test_wrong_issuer_rejected(auth_env):
    server, client = auth_env
    resp = _get(client, server.token(VALID_SUB, issuer="https://evil.supabase.co/auth/v1"))
    assert resp.status_code == 401
    assert "issuer" in resp.json()["detail"].lower()


def test_wrong_audience_rejected(auth_env):
    server, client = auth_env
    resp = _get(client, server.token(VALID_SUB, audience="not-authenticated"))
    assert resp.status_code == 401
    assert "audience" in resp.json()["detail"].lower()


def test_missing_audience_rejected(auth_env):
    server, client = auth_env
    assert _get(client, server.token(VALID_SUB, audience=None)).status_code == 401


def test_missing_issuer_rejected(auth_env):
    server, client = auth_env
    payload = {
        "sub": VALID_SUB, "aud": AUDIENCE, "exp": int(time.time()) + 3600,
    }
    assert _get(client, server.raw_token(payload)).status_code == 401


def test_missing_sub_rejected(auth_env):
    server, client = auth_env
    payload = {
        "iss": server.issuer, "aud": AUDIENCE, "exp": int(time.time()) + 3600,
    }
    assert _get(client, server.raw_token(payload)).status_code == 401


def test_missing_exp_rejected(auth_env):
    server, client = auth_env
    payload = {"sub": VALID_SUB, "iss": server.issuer, "aud": AUDIENCE}
    assert _get(client, server.raw_token(payload)).status_code == 401


def test_route_rejects_client_user_id(auth_env):
    server, client = auth_env
    resp = client.get(
        "/test",
        headers={"Authorization": f"Bearer {server.token(VALID_SUB)}"},
        params={"user_id": OTHER_SUB},
    )
    assert resp.status_code == 200
    assert resp.json()["user_id"] == VALID_SUB


def test_verified_claims_available_for_provisioning(auth_env):
    server, client = auth_env
    token = server.token(
        VALID_SUB,
        email="student@example.com",
        user_metadata={"name": "Student"},
    )
    resp = _get(client, token, path="/claims")
    assert resp.status_code == 200, resp.text
    assert resp.json()["claims"]["email"] == "student@example.com"
    assert resp.json()["claims"]["user_metadata"]["name"] == "Student"


def test_auth_claims_never_decode_unverified_tokens(auth_env):
    """A route without the auth dependency cannot synthesize claims."""
    _, client = auth_env
    resp = client.get("/unverified-claims")
    assert resp.status_code == 200
    assert resp.json() == {"claims": {}}


# ── No shared-secret compatibility path ────────────────────────


def test_jwks_client_uses_an_explicit_five_second_timeout(monkeypatch):
    import app.core.auth as auth_mod

    captured = {}

    class _Client:
        def __init__(self, url, **kwargs):
            captured.update(kwargs)

    auth_mod.reset_jwks_cache()
    monkeypatch.setattr(auth_mod, "PyJWKClient", _Client)
    auth_mod._get_jwks_client("https://example.test/jwks")
    assert captured.get("timeout") == 5
    auth_mod.reset_jwks_cache()


def test_es256_failure_has_no_shared_secret_fallback(auth_env):
    server, client = auth_env
    rogue = ec.generate_private_key(ec.SECP256R1())
    token = jwt.encode(
        {"sub": VALID_SUB, "iss": server.issuer, "aud": AUDIENCE,
         "exp": int(time.time()) + 3600},
        rogue,
        algorithm="ES256",
        headers={"kid": "test-es256-kid"},
    )
    assert _get(client, token).status_code == 401


if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__, "-v"]))
