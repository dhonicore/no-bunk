"""Unhandled errors must stay JSON and keep CORS headers.

A plain Starlette 500 is produced outside CORSMiddleware, so the browser
reports a CORS/network failure and the frontend cannot show the real
status. The middleware under test sits inside CORS and returns a normal
JSON response instead.
"""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient

from app.core.auth import get_current_user_id
from app.core.error_handling import UnhandledExceptionMiddleware
from app.main import app as real_app

ORIGIN = "https://nobunk.vercel.app"
LOCAL_ORIGIN = "http://localhost:5173"


def _app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(UnhandledExceptionMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[ORIGIN],
        allow_credentials=True,
        allow_methods=["GET"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.get("/boom")
    def boom():
        raise RuntimeError("internal detail that must not leak")

    return app


def test_unhandled_exception_returns_json_500_with_cors_headers():
    client = TestClient(_app(), raise_server_exceptions=False)
    resp = client.get("/boom", headers={"Origin": ORIGIN})
    assert resp.status_code == 500
    assert resp.json() == {"detail": "Internal server error"}
    assert resp.headers["access-control-allow-origin"] == ORIGIN
    assert "internal detail" not in resp.text


def test_unhandled_exception_without_origin_still_returns_json():
    client = TestClient(_app(), raise_server_exceptions=False)
    resp = client.get("/boom")
    assert resp.status_code == 500
    assert resp.json() == {"detail": "Internal server error"}


def test_real_app_keeps_cors_headers_on_unhandled_exception():
    """The middleware order in create_app must put CORS outside the catcher."""
    def explode():
        raise RuntimeError("boom")

    real_app.dependency_overrides[get_current_user_id] = explode
    try:
        client = TestClient(real_app, raise_server_exceptions=False)
        resp = client.get(
            "/api/version",
            headers={"Origin": LOCAL_ORIGIN},
        )
        assert resp.status_code == 500
        assert resp.json() == {"detail": "Internal server error"}
        assert resp.headers["access-control-allow-origin"] == LOCAL_ORIGIN
        assert "boom" not in resp.text
    finally:
        real_app.dependency_overrides.pop(get_current_user_id, None)
