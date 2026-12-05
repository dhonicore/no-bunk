"""Request deadline middleware regressions."""

import asyncio

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.deadline import RequestDeadlineMiddleware


def _app(timeout: float = 0.05) -> FastAPI:
    app = FastAPI()
    app.add_middleware(RequestDeadlineMiddleware, timeout_seconds=timeout)

    @app.get("/slow")
    async def slow():
        await asyncio.sleep(0.2)
        return {"ok": True}

    @app.get("/api/health")
    async def health():
        await asyncio.sleep(0.2)
        return {"status": "ok"}

    return app


def test_slow_request_returns_504_with_retry_after():
    resp = TestClient(_app()).get("/slow")
    assert resp.status_code == 504
    assert resp.headers["retry-after"] == "2"
    assert "timed out" in resp.json()["detail"]


def test_health_is_exempt_from_deadline():
    resp = TestClient(_app()).get("/api/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
