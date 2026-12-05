"""Structured request logging and correlation-ID regressions."""

import json
import logging

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.observability import (
    RequestContextMiddleware,
    get_request_id,
    scrub_sentry_event,
)


def _app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(RequestContextMiddleware)

    @app.get("/probe")
    def probe():
        return {"request_id": get_request_id()}

    return app


def test_request_id_is_generated_and_returned(caplog):
    caplog.set_level(logging.INFO, logger="nobunk.request")
    resp = TestClient(_app()).get("/probe")
    assert resp.status_code == 200
    request_id = resp.headers["x-request-id"]
    assert len(request_id) == 32
    assert resp.json()["request_id"] == request_id

    lines = [r.getMessage() for r in caplog.records if r.name == "nobunk.request"]
    assert len(lines) == 1
    payload = json.loads(lines[0])
    assert payload["request_id"] == request_id
    assert payload["path"] == "/probe"
    assert payload["status"] == 200
    assert "duration_ms" in payload


def test_safe_client_request_id_is_echoed():
    resp = TestClient(_app()).get(
        "/probe", headers={"X-Request-ID": "support-case-1234"}
    )
    assert resp.headers["x-request-id"] == "support-case-1234"
    assert resp.json()["request_id"] == "support-case-1234"


def test_unsafe_client_request_id_is_replaced():
    resp = TestClient(_app()).get(
        "/probe", headers={"X-Request-ID": "bad id with spaces"}
    )
    assert resp.headers["x-request-id"] != "bad id with spaces"
    assert len(resp.headers["x-request-id"]) == 32


def test_query_string_and_headers_are_not_logged(caplog):
    caplog.set_level(logging.INFO, logger="nobunk.request")
    resp = TestClient(_app()).get(
        "/probe?token=super-secret&email=student@example.com",
        headers={"Authorization": "Bearer super-secret"},
    )
    assert resp.status_code == 200
    line = next(r.getMessage() for r in caplog.records if r.name == "nobunk.request")
    assert "super-secret" not in line
    assert "student@example.com" not in line
    assert "Authorization" not in line
    assert json.loads(line)["path"] == "/probe"


def test_sentry_event_scrubbing_removes_credentials_and_body():
    event = {
        "request": {
            "data": {"email": "student@example.com"},
            "cookies": {"session": "secret"},
            "headers": {
                "Authorization": "Bearer secret",
                "apikey": "secret",
                "Cookie": "secret",
                "Content-Type": "application/json",
            },
        }
    }
    scrubbed = scrub_sentry_event(event)
    request = scrubbed["request"]
    assert "data" not in request
    assert "cookies" not in request
    assert request["headers"] == {"Content-Type": "application/json"}
