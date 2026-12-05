"""Structured request logging and correlation IDs.

Every HTTP request gets a request ID (client-supplied only if it is a safe
token, otherwise generated). The ID is:

  * returned in the ``X-Request-ID`` response header;
  * attached to the request log line;
  * available to error handlers through a context variable.

Logs deliberately contain only method, path, status, duration and request ID.
Query strings, headers, tokens, emails, names and attendance rows are never
logged. The path can contain a semester UUID, which is configuration data, not
student data.
"""

from __future__ import annotations

import json
import logging
import re
import time
import uuid
from contextvars import ContextVar

from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("nobunk.request")

_request_id: ContextVar[str] = ContextVar("request_id", default="")
_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


def get_request_id() -> str:
    return _request_id.get()


def scrub_sentry_event(event: dict, _hint=None) -> dict:
    """Remove credentials, cookies and request bodies from a Sentry event."""
    request = event.get("request")
    if isinstance(request, dict):
        request.pop("data", None)
        request.pop("cookies", None)
        headers = request.get("headers")
        if isinstance(headers, dict):
            for name in list(headers):
                if name.lower() in {
                    "authorization", "apikey", "cookie", "set-cookie",
                }:
                    headers.pop(name, None)
    return event


def _request_id_from_headers(scope: Scope) -> str:
    for key, value in scope.get("headers", []):
        if key.lower() == b"x-request-id":
            candidate = value.decode("latin-1", errors="ignore").strip()
            if _SAFE_ID.match(candidate):
                return candidate
    return uuid.uuid4().hex


class RequestContextMiddleware:
    """Attach a request ID, emit one structured access log, add the header."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = _request_id_from_headers(scope)
        token = _request_id.set(request_id)
        started = time.perf_counter()
        status_code = 500

        async def send_with_context(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                headers = list(message.get("headers", []))
                headers.append((b"x-request-id", request_id.encode("latin-1")))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_context)
        finally:
            duration_ms = (time.perf_counter() - started) * 1000
            logger.info(
                json.dumps({
                    "event": "request",
                    "request_id": request_id,
                    "method": scope.get("method", ""),
                    "path": scope.get("path", ""),
                    "status": status_code,
                    "duration_ms": round(duration_ms, 1),
                }, separators=(",", ":")),
            )
            _request_id.reset(token)
