"""Conservative HTTP response headers for the JSON API.

Headers are injected at the ASGI level (not as ordinary middleware) so they
are also present on responses produced by Starlette's own request-body-size
middleware, which sits outside the application middleware stack.
"""

from __future__ import annotations

from starlette.datastructures import MutableHeaders
from fastapi import FastAPI

_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
}
_HSTS = "max-age=31536000; includeSubDomains"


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
            await send(message)

        await super().__call__(scope, receive, send_with_headers)
