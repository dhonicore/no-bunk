"""
Supabase JWT authentication dependency for FastAPI.

Verifies the Bearer token from Supabase Auth and returns the
authenticated user's UUID (the JWT `sub` claim).

Verification strategy — the token's own `alg`/`kid` headers decide
which key verifies it (no algorithm confusion, no silent downgrade):

1. ES256 + kid  → Supabase JWT Signing Keys. The public key matching
   `kid` is fetched from the project's JWKS endpoint
   ({SUPABASE_URL}/auth/v1/.well-known/jwks.json) and used for
   signature verification. This is how current Supabase projects
   sign access tokens.
2. HS256 (no kid) → legacy HS256 shared secret (SUPABASE_JWT_SECRET).
   Only for older Supabase projects that predate signing keys.

Both paths validate signature, expiry, issuer
({SUPABASE_URL}/auth/v1) and audience ("authenticated").

Fail-closed: anything that cannot be positively verified
(unreachable JWKS, unknown kid, bad signature, wrong iss/aud,
expired, unsupported alg) raises 401. JWKS transport failures are
logged as warnings so the real cause is visible in production logs
instead of surfacing as a misleading "alg not allowed" error.

Also stores the raw access token on request.state.access_token
so downstream dependencies (e.g. get_user_db) can forward it
to Supabase PostgREST for RLS enforcement.
"""

import logging

import jwt
from jwt import PyJWKClient
from jwt.exceptions import PyJWKClientError
from fastapi import Request, HTTPException
from app.core.config import get_settings

logger = logging.getLogger(__name__)

_JWKS_PATH = "/auth/v1/.well-known/jwks.json"
_ASYMMETRIC_ALGS = ("ES256",)
_EXPECTED_AUDIENCE = "authenticated"
_CLOCK_SKEW_LEEWAY_S = 10

# Cached JWKS client, keyed by URL so tests/settings changes re-create it
_jwks_client: PyJWKClient | None = None
_jwks_client_url: str | None = None


def _get_jwks_client(jwks_url: str) -> PyJWKClient:
    global _jwks_client, _jwks_client_url
    if _jwks_client is None or _jwks_client_url != jwks_url:
        # NOTE: no `timeout` kwarg on purpose — older PyJWT versions
        # reject it with TypeError, which would escape as a 500.
        _jwks_client = PyJWKClient(jwks_url, cache_keys=True)
        _jwks_client_url = jwks_url
    return _jwks_client


def reset_jwks_cache() -> None:
    """Reset the cached JWKS client. Useful for testing."""
    global _jwks_client, _jwks_client_url
    _jwks_client = None
    _jwks_client_url = None


def _expected_issuer(settings) -> str:
    return f"{(settings.supabase_url or '').rstrip('/')}/auth/v1"


def _decode_token(token: str, settings) -> dict:
    """Decode and verify a JWT against the key its headers name."""
    try:
        header = jwt.get_unverified_header(token)
    except jwt.InvalidTokenError as e:
        raise jwt.InvalidTokenError(f"Malformed token: {e}")

    alg = header.get("alg")
    kid = header.get("kid")

    decode_kwargs = {
        "options": {"require": ["sub", "exp"]},
        "issuer": _expected_issuer(settings),
        "audience": _EXPECTED_AUDIENCE,
        "leeway": _CLOCK_SKEW_LEEWAY_S,
    }

    # 1. Supabase JWT Signing Keys (ES256): verify with the JWKS public key.
    # The except-Exception below is deliberate: key lookup involves
    # network I/O and third-party parsing, any failure of which must
    # fail CLOSED as 401 (never escape as a 500). The real cause is
    # logged for production diagnostics.
    if alg in _ASYMMETRIC_ALGS and kid:
        try:
            client = _get_jwks_client(f"{settings.supabase_url}{_JWKS_PATH}")
            signing_key = client.get_signing_key_from_jwt(token)
        except Exception as e:
            logger.warning("JWKS key lookup failed (kid=%s): %s: %s", kid, type(e).__name__, e)
            raise jwt.InvalidTokenError(
                f"No matching JWKS signing key (kid={kid!r})"
            )
        try:
            return jwt.decode(token, signing_key.key, algorithms=[alg], **decode_kwargs)
        except (jwt.ExpiredSignatureError, jwt.InvalidIssuerError, jwt.InvalidAudienceError):
            raise  # definitive verdicts — never fall back on claim failures
        except jwt.InvalidTokenError as e:
            raise jwt.InvalidTokenError(f"ES256 signature verification failed: {e}")

    # 2. Legacy HS256 shared secret (older Supabase projects).
    if alg == "HS256":
        if not settings.supabase_jwt_secret:
            raise jwt.InvalidTokenError("HS256 verification not configured")
        return jwt.decode(
            token,
            settings.supabase_jwt_secret,
            algorithms=["HS256"],
            **decode_kwargs,
        )

    raise jwt.InvalidTokenError(f"Unsupported token algorithm: {alg!r}")


def get_auth_claims(request: Request) -> dict:
    """
    Return the verified JWT claims (email, user_metadata, ...) for provisioning.

    Reads the raw token stored on request.state.access_token by
    get_current_user_id and decodes it WITHOUT verification (it was
    already verified moments ago in the same request). Returns {}
    when no token is available (e.g. tests that override auth).
    """
    token = getattr(request.state, "access_token", None)
    if not token:
        return {}
    try:
        return jwt.decode(token, options={"verify_signature": False})
    except jwt.InvalidTokenError:
        return {}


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
