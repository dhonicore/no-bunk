from fastapi import Request, HTTPException, Depends
from supabase import create_client, Client
from supabase.lib.client_options import SyncClientOptions
from app.core.config import get_settings
from app.core.auth import get_current_user_id

_client: Client | None = None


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
            "apikey": settings.supabase_key,
            "Authorization": f"Bearer {token}",
        }
    )
    return create_client(settings.supabase_url, settings.supabase_key, options)


def reset_db() -> None:
    """Reset the cached client. Useful for testing or reconnection."""
    global _client
    _client = None
