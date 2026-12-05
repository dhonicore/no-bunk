from pydantic_settings import BaseSettings
from functools import lru_cache
from urllib.parse import urlsplit


# Explicitly enumerated so a wildcard never silently widens a credentialed API.
CORS_ALLOWED_METHODS = ["GET", "POST", "PATCH", "DELETE", "OPTIONS"]
CORS_ALLOWED_HEADERS = ["Authorization", "Content-Type", "X-Request-ID"]


class Settings(BaseSettings):
    supabase_url: str = ""
    supabase_key: str = ""

    # Server-only key for scripts/backfill_baseline_as_of.py (RLS would hide
    # other users' rows from supabase_key). Declared so .env / the platform may
    # define it without breaking startup — never read by the app itself.
    supabase_service_role_key: str = ""

    # Comma-separated list of allowed CORS origins.
    # In development, defaults to localhost. In production, set to your domain.
    # Example: "https://app.nobunk.com,https://www.nobunk.com"
    cors_origins: str = ""

    # HTTP hardening / rate limiting. Enable trusted proxy headers ONLY behind
    # a proxy you control (Render/Vercel); otherwise X-Forwarded-For is
    # client-spoofable and would let an attacker reset their own bucket.
    # Default to production-like behaviour so interactive docs are not exposed
    # merely because an operator forgot to set the variable.
    environment: str = "production"
    trust_proxy_headers: bool = False
    enforce_https: bool = False
    allowed_hosts: str = ""
    rate_limit_enabled: bool = True
    rate_limit_in_tests: bool = False
    rate_limit_per_minute: int = 120
    rate_limit_expensive_per_minute: int = 20
    rate_limit_per_user: bool = True
    # When set, rate limiting is shared across workers/instances via Redis and
    # storage failures fail closed. Leave empty only for local/dev or when an
    # edge WAF is the authoritative control.
    rate_limit_redis_url: str = ""
    rate_limit_redis_timeout: float = 0.2
    rate_limit_redis_prefix: str = "nobunk:rl:"
    # Request bodies are bounded before JSON parsing (413 on larger bodies).
    max_request_body_bytes: int = 65_536

    # ── Dependency deadlines and retries ──────────────────────
    # Every PostgREST call is bounded. Budgets are deliberately below the
    # platform's request timeout so the API returns a typed 503 instead of
    # being killed with an opaque gateway error. Reads may retry transient
    # failures; writes never do (attendance mutations are reconciled, not
    # replayed).
    db_connect_timeout: float = 3.0
    db_read_timeout: float = 8.0
    db_write_timeout: float = 8.0
    db_pool_timeout: float = 3.0
    db_read_attempts: int = 2
    db_retry_base_delay: float = 0.15
    db_retry_max_delay: float = 0.6
    # Bounded per-token Supabase client cache. Reusing one httpx connection
    # pool avoids a fresh TLS handshake to Supabase on every request.
    db_client_cache_size: int = 64
    db_client_cache_ttl: float = 300.0
    # Total request budget advertised to clients (seconds). The frontend
    # uses a slightly larger AbortController deadline.
    request_timeout_seconds: float = 20.0
    request_deadline_seconds: float = 20.0
    # Observability (both optional; empty = disabled, no crash in tests).
    # SENTRY_DSN enables server error reporting (free tier). SERVER_TIMING
    # adds a `Server-Timing` response header with total request time, which
    # is dominated by Supabase round trips — the audit's baseline metric.
    sentry_dsn: str = ""
    server_timing_enabled: bool = True

    # Unknown keys (platform-injected env vars, future script-only settings)
    # must never crash the app at import time.
    model_config = {"env_file": ".env", "env_file_encoding": "utf-8", "extra": "ignore"}

    @property
    def cors_origin_list(self) -> list[str]:
        """Parse and validate the CORS allowlist; fail closed on wildcards."""
        raw = self.cors_origins.strip()
        if not raw:
            return [
                "http://localhost:5173",
                "http://localhost:5174",
            ]
        origins = [o.strip() for o in raw.split(",") if o.strip()]
        if not origins:
            raise ValueError("CORS_ORIGINS must contain at least one origin")
        for origin in origins:
            if "*" in origin:
                raise ValueError(
                    "CORS_ORIGINS cannot contain '*' when credentials are enabled"
                )
            parts = urlsplit(origin)
            if parts.scheme not in ("http", "https") or not parts.netloc:
                raise ValueError(
                    f"CORS_ORIGINS entries must be absolute http(s) origins: {origin!r}"
                )
            if parts.path not in ("", "/") or parts.query or parts.fragment:
                raise ValueError(
                    f"CORS_ORIGINS entries must be origins without path/query: {origin!r}"
                )
        return origins

    @property
    def is_production(self) -> bool:
        return self.environment.strip().lower() in {"production", "prod"}

    @property
    def allowed_host_list(self) -> list[str]:
        return [h.strip() for h in self.allowed_hosts.split(",") if h.strip()]

    @property
    def expensive_paths(self) -> tuple[str, ...]:
        return (
            "/api/attendance/record/bulk",
            "/api/attendance/baseline",
            "/api/home",
        )

    @property
    def cors_methods(self) -> list[str]:
        return list(CORS_ALLOWED_METHODS)

    @property
    def cors_headers(self) -> list[str]:
        return list(CORS_ALLOWED_HEADERS)


@lru_cache
def get_settings() -> Settings:
    return Settings()
