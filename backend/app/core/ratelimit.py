"""Request throttling with an optional distributed Redis backend.

Default backend: a bounded in-process sliding window. This is appropriate for
local development and a single API worker only. For multi-worker / multi-
replica production, set ``RATE_LIMIT_REDIS_URL``: the Redis backend uses an
atomic Lua sliding-window script, so every worker and instance shares one
bucket. If Redis is configured but unavailable, requests are DENIED (fail
closed) rather than being allowed through an unreliable fallback.

Keys are derived from the authenticated user's verified JWT ``sub`` when a
valid token is present, otherwise from the direct client address (or the
rightmost X-Forwarded-For hop only when a trusted proxy is configured).
"""

from __future__ import annotations

import os
import secrets
import threading
import time
from collections import deque

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

_WINDOW_SECONDS = 60
_WINDOW_MS = _WINDOW_SECONDS * 1000
_MAX_TRACKED_CLIENTS = 10_000

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
    ),
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
}

# Atomic sliding-window counter. Members are unique so simultaneous requests
# in the same millisecond are all counted. Keys expire to avoid unbounded
# growth in Redis.
_LUA_SLIDING_WINDOW = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
redis.call('ZREMRANGEBYSCORE', key, 0, now - window)
local count = redis.call('ZCARD', key)
if count >= limit then
    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    local retry = 1
    if oldest[2] then
        retry = math.max(1, math.ceil((tonumber(oldest[2]) + window - now) / 1000))
    end
    return {0, retry, count}
end
redis.call('ZADD', key, now, ARGV[4])
redis.call('PEXPIRE', key, window)
return {1, limit - count - 1, count + 1}
"""


class InMemoryBackend:
    """Single-process sliding window (development / one worker only)."""

    def __init__(self) -> None:
        self._buckets: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, limit: int, now: float) -> tuple[bool, int]:
        cutoff = now - _WINDOW_SECONDS
        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                bucket = deque()
                self._buckets[key] = bucket
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                retry = max(1, int(bucket[0] + _WINDOW_SECONDS - now) + 1)
                self._prune(cutoff)
                return False, retry
            bucket.append(now)
            remaining = limit - len(bucket)
            self._prune(cutoff)
            return True, remaining

    def _prune(self, cutoff: float) -> None:
        if len(self._buckets) <= _MAX_TRACKED_CLIENTS:
            return
        empty = [k for k, v in self._buckets.items() if not v or v[-1] <= cutoff]
        for key in empty[: len(self._buckets) - _MAX_TRACKED_CLIENTS]:
            self._buckets.pop(key, None)
        while len(self._buckets) > _MAX_TRACKED_CLIENTS:
            self._buckets.pop(next(iter(self._buckets)))


class RedisBackend:
    """Shared sliding window across all workers and instances."""

    def __init__(self, url: str, timeout: float, prefix: str) -> None:
        import redis  # optional dependency; only needed in distributed mode

        self._client = redis.Redis.from_url(
            url,
            socket_timeout=timeout,
            socket_connect_timeout=timeout,
            decode_responses=True,
        )
        self._prefix = prefix

    def allow(self, key: str, limit: int, now: float) -> tuple[bool, int]:
        result = self._client.eval(
            _LUA_SLIDING_WINDOW,
            1,
            f"{self._prefix}{key}",
            int(now * 1000),
            _WINDOW_MS,
            limit,
            secrets.token_hex(8),
        )
        return bool(int(result[0])), int(result[1])


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, settings) -> None:
        super().__init__(app)
        self.settings = settings
        if getattr(settings, "rate_limit_redis_url", ""):
            self._backend = RedisBackend(
                settings.rate_limit_redis_url,
                getattr(settings, "rate_limit_redis_timeout", 0.2),
                getattr(settings, "rate_limit_redis_prefix", "nobunk:rl:"),
            )
        else:
            self._backend = InMemoryBackend()

    def _client_key(self, request: Request) -> str:
        if self.settings.trust_proxy_headers:
            forwarded = request.headers.get("x-forwarded-for", "")
            if forwarded:
                # Proxies APPEND the peer they received the request from, so
                # the rightmost hop is the one set by our trusted edge proxy.
                # The leftmost hop is client-controlled and would let an
                # attacker rotate XFF to get a fresh bucket on every request.
                return forwarded.rsplit(",", 1)[-1].strip()
        client = request.client
        return client.host if client else "unknown"

    def _subject_key(self, request: Request) -> str | None:
        """Verified user identity for per-user limits; never trusts a header.

        The limiter runs before route dependencies, so verification is done
        here using the real auth dependency. It caches the verified claims on
        request.state, which the route dependency then reuses (no double
        verification). Invalid tokens simply fall back to the IP bucket; the
        route still rejects them with 401.
        """
        if not getattr(self.settings, "rate_limit_per_user", True):
            return None
        claims = getattr(request.state, "auth_claims", None)
        if isinstance(claims, dict) and claims.get("sub"):
            return f"user:{claims['sub']}"
        if not request.headers.get("Authorization", "").startswith("Bearer "):
            return None
        try:
            from app.core.auth import get_current_user_id

            sub = get_current_user_id(request)
        except Exception:
            return None
        return f"user:{sub}" if sub else None

    async def dispatch(self, request: Request, call_next):
        settings = self.settings
        path = request.url.path
        in_tests = bool(os.environ.get("PYTEST_CURRENT_TEST")) and not getattr(
            settings, "rate_limit_in_tests", False
        )
        if (
            not settings.rate_limit_enabled
            or in_tests
            or not path.startswith("/api/")
            or path == "/api/health"
        ):
            return await call_next(request)

        expensive = any(
            path == prefix or path.startswith(prefix + "/")
            for prefix in settings.expensive_paths
        )
        limit = (
            settings.rate_limit_expensive_per_minute
            if expensive
            else settings.rate_limit_per_minute
        )
        key = self._subject_key(request) or f"ip:{self._client_key(request)}"
        # Redis scores MUST use wall-clock time: monotonic() has a per-host
        # origin, so replicas would never agree on the sliding window.
        now = time.time() if isinstance(self._backend, RedisBackend) else time.monotonic()
        try:
            allowed, remaining = self._backend.allow(key, limit, now)
        except Exception:
            # Shared storage is authoritative in distributed mode: if it is
            # unavailable we deny rather than silently switching to an
            # unreliable local bucket that each worker would reset.
            return JSONResponse(
                status_code=503,
                content={"detail": "Rate limiter temporarily unavailable"},
                headers={**SECURITY_HEADERS, "Retry-After": "10"},
            )
        if not allowed:
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many requests"},
                headers={
                    **SECURITY_HEADERS,
                    "Retry-After": str(remaining),
                    "X-RateLimit-Limit": str(limit),
                    "X-RateLimit-Remaining": "0",
                },
            )

        response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(limit)
        response.headers["X-RateLimit-Remaining"] = str(remaining)
        return response
