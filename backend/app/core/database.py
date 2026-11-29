from hashlib import sha256
from logging import getLogger
from urllib.parse import urlsplit

from fastapi import Request, HTTPException, Depends
from supabase import create_client, Client
from supabase.lib.client_options import SyncClientOptions
from app.core.config import get_settings
from app.core.auth import get_current_user_id

logger = getLogger(__name__)

_client: Client | None = None
_config_diag_logged = False


def _log_supabase_config_once() -> None:
    """Temporary startup diagnostic: key METADATA only, never secrets.

    Logs the project host and non-reversible key metadata only: length, a
    short fingerprint, whitespace flags, and whether the key looks
    publishable. No part of the key value is ever logged, so a misconfigured
    secret key cannot leak through this diagnostic.
    Runs once per process, immediately before the first create_client.
    """
    global _config_diag_logged
    if _config_diag_logged:
        return
    _config_diag_logged = True
    try:
        settings = get_settings()
        url = settings.supabase_url or ""
        key = settings.supabase_key or ""
        logger.warning(
            "supabase config diag: host=%s url_ws=%s key_len=%d "
            "key_fp=%s key_ws=%s looks_publishable=%s",
            urlsplit(url).hostname or "",
            url != url.strip(),
            len(key),
            sha256(key.encode()).hexdigest()[:12],
            key != key.strip(),
            key.startswith("sb_publishable_"),
        )
    except Exception as e:
        logger.warning("supabase config diag failed: %s: %s", type(e).__name__, e)


def get_db() -> Client:
    """Return the singleton Supabase client using the anon/publishable key.

    Use for public/shared tables (subjects, semester_config, phases,
    timetable_entries, timetable_overrides, holidays, events) where
    row-level user isolation is not required.
    """
    global _client
    if _client is None:
        settings = get_settings()
        if not settings.supabase_url or not settings.supabase_key:
            raise RuntimeError(
                "SUPABASE_URL and SUPABASE_KEY must be set in .env"
            )
        _log_supabase_config_once()
        _client = create_client(settings.supabase_url, settings.supabase_key)
    return _client


def get_user_db(
    request: Request,
    _user_id: str = Depends(get_current_user_id),
) -> Client:
    """Create a per-request Supabase client authenticated as the requesting user.

    The user's JWT (stored on request.state.access_token by get_current_user_id)
    is forwarded to PostgREST via the Authorization header.  This lets Supabase
    evaluate ``auth.uid()`` in RLS policies so that users can only access
    their own rows in user-scoped tables (users, attendance_records,
    attendance_baselines).

    The _user_id parameter forces FastAPI to resolve get_current_user_id first,
    which guarantees request.state.access_token is set.
    """
    settings = get_settings()

    token = getattr(request.state, "access_token", None)
    if not token:
        raise HTTPException(
            status_code=401,
            detail="Access token not available",
        )

    options = SyncClientOptions(
        headers={
            "Authorization": f"Bearer {token}",
        }
    )
    _log_supabase_config_once()
    return create_client(settings.supabase_url, settings.supabase_key, options)


def reset_db() -> None:
    """Reset the cached client. Useful for testing or reconnection."""
    global _client
    _client = None
