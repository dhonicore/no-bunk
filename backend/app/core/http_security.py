"""Conservative HTTP response headers for the JSON API.

Headers are injected at the ASGI level (not as ordinary middleware) so they
are also present on responses produced by Starlette's own request-body-size
middleware, which sits outside the application middleware stack.
"""

from __future__ import annotations

import time

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope
from fastapi import FastAPI

_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
}
_HSTS = "max-age=31536000; includeSubDomains"

# Single canonical copy: ratelimit.py imports this instead of maintaining
# its own duplicate (which also sent HSTS unconditionally — meaningless on
# plain HTTP and now dropped; ASGI layer adds HSTS on https responses).
SECURITY_HEADERS = dict(_HEADERS)


class ServerTimingMiddleware:
    """Add `Server-Timing: total;dur=<ms>` to every response.

    Total time is dominated by Supabase PostgREST round trips (the audit's
    0.3–1.5 s baseline), so it doubles as the DB-time signal until per-query
    spans exist. Disabled via `server_timing_enabled=False` (tests keep it
    on: it is additive and never changes bodies).
    """

    def __init__(self, app: ASGIApp, enabled: bool = True):
        self.app = app
        self.enabled = enabled

    async def __call__(self, scope: Scope, receive: Receive, send):
        if scope["type"] != "http" or not self.enabled:
            await self.app(scope, receive, send)
            return
        start = time.perf_counter()

        async def send_with_timing(message: Message):
            if message["type"] == "http.response.start":
                elapsed_ms = (time.perf_counter() - start) * 1000
                headers = MutableHeaders(scope=message)
                headers.append("Server-Timing", f"total;dur={elapsed_ms:.1f}")
            await send(message)

        await self.app(scope, receive, send_with_timing)


class SecurityHeadersApp(FastAPI):
    """FastAPI whose every HTTP response carries the baseline headers."""

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await super().__call__(scope, receive, send)
            return

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in _HEADERS.items():
                    headers.setdefault(name, value)
                if scope.get("scheme") == "https":
                    headers.setdefault("Strict-Transport-Security", _HSTS)
                # Authenticated API responses must never be stored by a
                # browser, proxy or CDN. Static assets are served by Vercel
                # with immutable caching and never pass through this app.
                if str(scope.get("path", "")).startswith("/api/"):
                    headers.setdefault("Cache-Control", "no-store")
                    headers.setdefault("Pragma", "no-cache")
                    vary = headers.get("Vary")
                    if vary:
                        if "authorization" not in vary.lower():
                            headers["Vary"] = f"{vary}, Authorization"
                    else:
                        headers["Vary"] = "Authorization"
            await send(message)

        await super().__call__(scope, receive, send_with_headers)
