"""Total request deadline.

Per-query timeouts bound each database call, but an endpoint can issue several
queries. This middleware caps the whole request so a client never waits
indefinitely and the platform never kills the process with an opaque gateway
error. It returns a JSON 504 with ``Retry-After`` when the budget is exceeded.

Health/readiness probes are exempt: they have their own bounded dependency
checks and must report 503 (not 504) when the database is unavailable.
"""

from __future__ import annotations

import asyncio
import logging

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger(__name__)


class RequestDeadlineMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        timeout_seconds: float = 20.0,
        exempt_paths: tuple[str, ...] = ("/api/health", "/api/ready"),
    ) -> None:
        self.app = app
        self.timeout_seconds = max(0.01, timeout_seconds)
        self.exempt_paths = set(exempt_paths)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path") in self.exempt_paths:
            await self.app(scope, receive, send)
            return

        response_started = False

        async def send_with_state(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await asyncio.wait_for(
                self.app(scope, receive, send_with_state),
                timeout=self.timeout_seconds,
            )
        except asyncio.TimeoutError:
            logger.warning(
                "request deadline exceeded method=%s path=%s budget_s=%.1f",
                scope.get("method", ""),
                scope.get("path", ""),
                self.timeout_seconds,
            )
            if response_started:
                # Too late to replace a partially sent response.
                raise
            response = JSONResponse(
                {"detail": "The request timed out. Please retry."},
                status_code=504,
                headers={"Retry-After": "2"},
            )
            await response(scope, receive, send)
