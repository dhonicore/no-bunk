"""Turn unhandled exceptions into a JSON 500 that still carries CORS headers.

Starlette's ``ServerErrorMiddleware`` sits outside user middleware, so its
plain-text 500 response bypasses ``CORSMiddleware``. A browser then reports
the request as a CORS/network failure, and the frontend cannot map the real
HTTP status to an actionable message. This middleware sits *inside* CORS:
it catches the exception first, logs it server-side, and returns a normal
JSON response that the outer CORS layer can decorate.

Internal details are never echoed to the client.
"""

from __future__ import annotations

import logging

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.observability import get_request_id

logger = logging.getLogger(__name__)


class UnhandledExceptionMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        response_started = False

        async def send_with_state(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, receive, send_with_state)
        except Exception:
            logger.exception(
                "Unhandled exception request_id=%s while processing %s %s",
                get_request_id(),
                scope.get("method", ""),
                scope.get("path", ""),
            )
            if response_started:
                # Too late to replace a partially sent response; let the
                # server close the connection rather than corrupt it.
                raise
            response = JSONResponse(
                {"detail": "Internal server error"},
                status_code=500,
            )
            await response(scope, receive, send)
