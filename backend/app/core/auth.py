"""
Supabase JWT authentication dependency for FastAPI.

Verifies the Bearer token from Supabase Auth and returns the
authenticated user's UUID (the JWT `sub` claim).

Verification strategy — ES256 only:

  ES256 + kid  → Supabase JWT Signing Keys. The public key matching
    `kid` is fetched from the project's JWKS endpoint
    ({SUPABASE_URL}/auth/v1/.well-known/jwks.json) and used for
    signature verification. This is how current Supabase projects
    sign access tokens.

There is intentionally NO shared-secret (HS256) compatibility path. A
public JWKS `kid` must never be usable as an HMAC secret, and no token
header may select a signing algorithm. Any token that is not ES256 with
a resolvable, trusted `kid` is rejected.

Both signature and claims are validated: expiry, issuer
({SUPABASE_URL}/auth/v1), audience ("authenticated"), and the required
`sub`/`exp` claims.

Fail-closed: anything that cannot be positively verified
(unreachable JWKS, unknown kid, bad signature, wrong iss/aud,
expired, unsupported alg) raises 401. JWKS transport failures are
logged as warnings so the real cause is visible in production logs
instead of surfacing as a misleading "alg not allowed" error.

The verified claims are stored on ``request.state.auth_claims`` for
downstream provisioning, and the raw access token on
``request.state.access_token`` so ``get_user_db`` can forward it to
Supabase PostgREST for RLS enforcement. Claims are never re-decoded
unverified.
"""

import logging

import jwt
from jwt import PyJWKClient
from fastapi import Request, HTTPException
from app.core.config import get_settings

logger = logging.getLogger(__name__)

_JWKS_PATH = "/auth/v1/.well-known/jwks.json"
_ALLOWED_ALG = "ES256"
_EXPECTED_AUDIENCE = "authenticated"
_CLOCK_SKEW_LEEWAY_S = 10

# Cached JWKS client, keyed by URL so tests/settings changes re-create it
_jwks_client: PyJWKClient | None = None
_jwks_client_url: str | None = None


def _get_jwks_client(jwks_url: str) -> PyJWKClient:
    global _jwks_client, _jwks_client_url
    if _jwks_client is None or _jwks_client_url != jwks_url:
        # Explicit short timeout: a stalled JWKS fetch must not hold an API
        # worker for PyJWT's default 30 seconds.
        _jwks_client = PyJWKClient(jwks_url, cache_keys=True, timeout=5)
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
    """Verify an ES256 Supabase access token using its JWKS signing key."""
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

    # The algorithm is fixed by the server, never by the token header. There
    # is no HS256/shared-secret path: a public JWKS `kid` must never be
    # confused with a signing secret.
    if alg != _ALLOWED_ALG or not kid:
        raise jwt.InvalidTokenError(
            f"Unsupported token algorithm/key: alg={alg!r}, kid_present={bool(kid)}"
        )

    # Key lookup involves network I/O and third-party parsing. Any failure
    # here must fail CLOSED as 401 (never escape as a 500 or fall back to a
    # weaker algorithm). The real cause is logged for diagnostics.
    try:
        client = _get_jwks_client(f"{settings.supabase_url}{_JWKS_PATH}")
        signing_key = client.get_signing_key_from_jwt(token)
    except Exception as e:
        logger.warning("JWKS key lookup failed (kid=%s): %s: %s", kid, type(e).__name__, e)
        raise jwt.InvalidTokenError(f"No matching JWKS signing key (kid={kid!r})")

    try:
        return jwt.decode(token, signing_key.key, algorithms=[_ALLOWED_ALG], **decode_kwargs)
    except (jwt.ExpiredSignatureError, jwt.InvalidIssuerError, jwt.InvalidAudienceError):
        raise  # definitive verdicts — never fall back on claim failures
    except jwt.InvalidTokenError as e:
        raise jwt.InvalidTokenError(f"ES256 signature verification failed: {e}")


def get_auth_claims(request: Request) -> dict:
    """
    Return the already-verified JWT claims for provisioning.

    ``get_current_user_id`` stores the verified payload on
    ``request.state.auth_claims``. This function never decodes a token
    itself: an unverified decode would let caller-controlled claims drive
    provisioning. Returns {} when no verified claims are available (e.g.
    tests that override the auth dependency).
    """
    claims = getattr(request.state, "auth_claims", None)
    return dict(claims) if isinstance(claims, dict) else {}


def get_current_user_id(request: Request) -> str:
    """
    Extract and verify the Supabase JWT from the Authorization header.

    Returns the user's UUID (JWT `sub` claim).
    Stores the verified claims and the raw token on request.state.
    Raises HTTP 401 for missing, malformed, invalid, or expired tokens.
    """
    # The rate-limit middleware verifies the token first and caches the
    # verified claims on request.state. Reuse them so token verification is
    # performed exactly once and only after cryptographic verification.
    cached = getattr(request.state, "auth_claims", None)
    cached_token = getattr(request.state, "access_token", None)
    bearer = request.headers.get("Authorization", "")
    if (
        isinstance(cached, dict)
        and cached.get("sub")
        and cached_token
        and bearer == f"Bearer {cached_token}"
    ):
        return str(cached["sub"])

    settings = get_settings()

    auth_header = bearer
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
    except jwt.InvalidIssuerError:
        raise HTTPException(status_code=401, detail="Invalid token issuer")
    except jwt.InvalidAudienceError:
        raise HTTPException(status_code=401, detail="Invalid token audience")
    except jwt.InvalidTokenError:
        # Internal verification details stay in server logs, never in responses.
        raise HTTPException(status_code=401, detail="Invalid token")

    sub = payload.get("sub")
    if not sub:
        raise HTTPException(status_code=401, detail="Token missing 'sub' claim")

    request.state.auth_claims = payload
    request.state.access_token = token

    return sub
