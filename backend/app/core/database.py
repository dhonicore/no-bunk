from collections import OrderedDict
from hashlib import sha256
from logging import getLogger
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit

import httpx
from fastapi import Request, HTTPException, Depends
from supabase import create_client, Client
from supabase.lib.client_options import SyncClientOptions
from app.core.config import get_settings
from app.core.auth import get_current_user_id

logger = getLogger(__name__)

_client: Client | None = None
_config_diag_logged = False

# One process-wide HTTP connection pool. Every Supabase client (public and
# per-user) shares it, so requests reuse TLS connections instead of paying a
# new handshake per call. Per-client Authorization headers still live on the
# Supabase client, never on this shared transport.
_http_client: httpx.Client | None = None
_http_lock = Lock()

# Bounded cache of user-scoped Supabase clients keyed by a hash of the JWT.
# Tokens are already held in memory for the request; the cache avoids
# rebuilding a client (and its PostgREST/auth wrappers) on every request.
# Entries expire with the token TTL and are evicted LRU.
_user_clients: OrderedDict[str, tuple[float, Client]] = OrderedDict()
_user_clients_lock = Lock()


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


def _get_http_client() -> httpx.Client:
    """Return the shared, bounded HTTP transport for Supabase calls."""
    global _http_client
    if _http_client is None:
        with _http_lock:
            if _http_client is None:
                settings = get_settings()
                _http_client = httpx.Client(
                    timeout=httpx.Timeout(
                        connect=settings.db_connect_timeout,
                        read=settings.db_read_timeout,
                        write=settings.db_write_timeout,
                        pool=settings.db_pool_timeout,
                    ),
                    limits=httpx.Limits(
                        max_connections=64,
                        max_keepalive_connections=24,
                        keepalive_expiry=30.0,
                    ),
                    follow_redirects=False,
                )
    return _http_client


def _client_options(headers: dict[str, str] | None = None) -> SyncClientOptions:
    settings = get_settings()
    return SyncClientOptions(
        headers=headers or {},
        postgrest_client_timeout=httpx.Timeout(
            connect=settings.db_connect_timeout,
            read=settings.db_read_timeout,
            write=settings.db_write_timeout,
            pool=settings.db_pool_timeout,
        ),
        # Retries are owned by app.core.db_ops so reads and writes have
        # different policies. The transport must not replay writes.
        postgrest_client_retry=False,
        httpx_client=_get_http_client(),
    )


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
        _client = create_client(
            settings.supabase_url,
            settings.supabase_key,
            _client_options(),
        )
    return _client


def get_user_db(
    request: Request,
    _user_id: str = Depends(get_current_user_id),
) -> Client:
    """Return a per-request Supabase client authenticated as the requesting user.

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

    key = sha256(token.encode()).hexdigest()
    now = monotonic()
    ttl = max(1.0, settings.db_client_cache_ttl)
    with _user_clients_lock:
        entry = _user_clients.get(key)
        if entry is not None:
            created, client = entry
            if now - created < ttl:
                _user_clients.move_to_end(key)
                return client
            _user_clients.pop(key, None)

    _log_supabase_config_once()
    client = create_client(
        settings.supabase_url,
        settings.supabase_key,
        _client_options({"Authorization": f"Bearer {token}"}),
    )
    with _user_clients_lock:
        _user_clients[key] = (now, client)
        _user_clients.move_to_end(key)
        max_size = max(1, settings.db_client_cache_size)
        while len(_user_clients) > max_size:
            _user_clients.popitem(last=False)
    return client


def reset_db() -> None:
    """Reset cached clients. Useful for testing or reconnection."""
    global _client, _http_client
    with _user_clients_lock:
        _user_clients.clear()
    with _http_lock:
        client, _http_client = _http_client, None
    _client = None
    if client is not None:
        try:
            client.close()
        except Exception:
            pass
