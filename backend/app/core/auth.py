"""
Supabase JWT authentication dependency for FastAPI.

Verifies the Bearer token from Supabase Auth and returns the
authenticated user's UUID (the JWT `sub` claim).

Verification strategy (in order):
1. Supabase JWT signing keys (ES256) — validated against the project's
   public JWKS at {SUPABASE_URL}/auth/v1/.well-known/jwks.json.
   This is how current Supabase projects sign tokens.
2. Legacy HS256 shared secret — fallback if SUPABASE_JWT_SECRET is set
   (older Supabase projects, or if signing keys are ever disabled).

Also stores the raw access token on request.state.access_token
so downstream dependencies (e.g. get_user_db) can forward it
to Supabase PostgREST for RLS enforcement.
"""

import jwt
from jwt import PyJWKClient
from fastapi import Request, HTTPException
from app.core.config import get_settings

# Cached JWKS client, keyed by URL so tests/settings changes re-create it
_jwks_client: PyJWKClient | None = None
_jwks_client_url: str | None = None


def _get_jwks_client(jwks_url: str) -> PyJWKClient:
    global _jwks_client, _jwks_client_url
    if _jwks_client is None or _jwks_client_url != jwks_url:
        _jwks_client = PyJWKClient(jwks_url, cache_keys=True, timeout=5)
        _jwks_client_url = jwks_url
    return _jwks_client


def reset_jwks_cache() -> None:
    """Reset the cached JWKS client. Useful for testing."""
    global _jwks_client, _jwks_client_url
    _jwks_client = None
    _jwks_client_url = None


def _decode_token(token: str, settings) -> dict:
    """Decode and verify a JWT. Tries JWKS (ES256) first, then legacy HS256."""
    # 1. Supabase JWT signing keys (ES256) via public JWKS
    try:
        client = _get_jwks_client(f"{settings.supabase_url}/auth/v1/.well-known/jwks.json")
        signing_key = client.get_signing_key_from_jwt(token)
        return jwt.decode(
            token,
            signing_key.key,
            algorithms=["ES256", "HS256"],
            options={"require": ["sub", "exp"]},
        )
    except jwt.ExpiredSignatureError:
        raise  # expired is expired regardless of signing method
    except Exception:
        pass  # fall through to legacy HS256

    # 2. Legacy HS256 shared secret fallback
    if settings.supabase_jwt_secret:
        return jwt.decode(
            token,
            settings.supabase_jwt_secret,
            algorithms=["HS256"],
            options={"require": ["sub", "exp"]},
        )

    raise jwt.InvalidTokenError("No valid signing key found")


def get_current_user_id(request: Request) -> str:
    """
    Extract and verify the Supabase JWT from the Authorization header.

    Returns the user's UUID (JWT `sub` claim).
    Stores the raw token on request.state.access_token for downstream use.
    Raises HTTP 401 for missing, malformed, invalid, or expired tokens.
    """
    settings = get_settings()

    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        raise HTTPException(
            status_code=401,
            detail="Missing or invalid Authorization header",
        )

    token = auth_header.split(" ", 1)[1]
    if not token:
        raise HTTPException(
            status_code=401,
            detail="Empty Bearer token",
        )

    try:
        payload = _decode_token(token, settings)
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token has expired")
    except jwt.InvalidTokenError as e:
        raise HTTPException(status_code=401, detail=f"Invalid token: {e}")

    sub = payload.get("sub")
    if not sub:
        raise HTTPException(status_code=401, detail="Token missing 'sub' claim")

    # Store raw token for get_user_db to forward to Supabase
    request.state.access_token = token

    return sub
