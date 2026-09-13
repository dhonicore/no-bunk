"""
Supabase JWT authentication dependency for FastAPI.

Verifies the Bearer token from Supabase Auth and returns the
authenticated user's UUID (the JWT `sub` claim).

Also stores the raw access token on request.state.access_token
so downstream dependencies (e.g. get_user_db) can forward it
to Supabase PostgREST for RLS enforcement.
"""

import jwt
from fastapi import Request, HTTPException
from app.core.config import get_settings


def get_current_user_id(request: Request) -> str:
    """
    Extract and verify the Supabase JWT from the Authorization header.

    Returns the user's UUID (JWT `sub` claim).
    Stores the raw token on request.state.access_token for downstream use.
    Raises HTTP 401 for missing, malformed, invalid, or expired tokens.
    """
    settings = get_settings()

    if not settings.supabase_jwt_secret:
        raise HTTPException(
            status_code=500,
            detail="SUPABASE_JWT_SECRET is not configured",
        )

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
        payload = jwt.decode(
            token,
            settings.supabase_jwt_secret,
            algorithms=["HS256"],
            options={"require": ["sub", "exp"]},
        )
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
