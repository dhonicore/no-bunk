"""Tiny local reverse proxy for integration tests.

Serves the JWKS endpoint the API verifies against and forwards
``/rest/v1/*`` to a PostgREST instance. This lets the real FastAPI app use
one ``SUPABASE_URL`` for both auth and PostgREST, exactly like Supabase.

Test-only; never used in production.
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

JWKS_PATH = "/auth/v1/.well-known/jwks.json"
REST_PREFIX = "/rest/v1"


def make_handler(jwks: dict, postgrest_base: str):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def _send(self, status: int, body: bytes, content_type: str):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _proxy(self):
            if not self.path.startswith(REST_PREFIX):
                self._send(404, b'{"error":"not found"}', "application/json")
                return
            target = postgrest_base + self.path[len(REST_PREFIX):]
            length = int(self.headers.get("Content-Length", "0") or 0)
            body = self.rfile.read(length) if length else None
            headers = {
                key: value
                for key, value in self.headers.items()
                if key.lower() not in {"host", "content-length", "connection"}
            }
            req = urllib.request.Request(
                target, data=body, headers=headers, method=self.command
            )
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    payload = resp.read()
                    self._send(
                        resp.status,
                        payload,
                        resp.headers.get("Content-Type", "application/json"),
                    )
            except urllib.error.HTTPError as exc:
                payload = exc.read()
                self._send(
                    exc.code,
                    payload,
                    exc.headers.get("Content-Type", "application/json"),
                )
            except Exception as exc:  # noqa: BLE001
                self._send(
                    502,
                    json.dumps({"error": type(exc).__name__}).encode(),
                    "application/json",
                )

        def do_GET(self):
            if self.path == JWKS_PATH:
                self._send(200, json.dumps(jwks).encode(), "application/json")
                return
            self._proxy()

        def do_POST(self):
            self._proxy()

        def do_PATCH(self):
            self._proxy()

        def do_DELETE(self):
            self._proxy()

        def do_PUT(self):
            self._proxy()

    return Handler


def main() -> int:
    if len(sys.argv) != 4:
        print("usage: proxy.py <jwks.json> <postgrest_base> <port>")
        return 2
    jwks = json.load(open(sys.argv[1], encoding="utf-8"))
    server = ThreadingHTTPServer(
        ("127.0.0.1", int(sys.argv[3])), make_handler(jwks, sys.argv[2])
    )
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
