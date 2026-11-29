"""Test-only ES256 signing-key server that emulates Supabase JWT signing keys.

Tests use this instead of the removed legacy HS256 path so they exercise the
real production verification code (JWKS lookup + ES256 signature + claims).
No production code imports this module.
"""

import base64
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import jwt
from cryptography.hazmat.primitives.asymmetric import ec

AUDIENCE = "authenticated"


def _b64url_uint(n: int) -> str:
    # JWK EC coordinates are FIXED-width big-endian (32 bytes for P-256).
    # Trimming leading zero bytes makes ~1% of keys invalid for PyJWT.
    raw = n.to_bytes(32, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


class JWKSKeyServer:
    """Serve a single EC public key at ``<base_url>/auth/v1/.well-known/jwks.json``."""

    def __init__(self, kid: str = "test-es256-kid"):
        self.kid = kid
        self._private_key = ec.generate_private_key(ec.SECP256R1())
        nums = self._private_key.public_key().public_numbers()
        self._jwks = {
            "keys": [{
                "kid": kid,
                "kty": "EC",
                "alg": "ES256",
                "use": "sig",
                "crv": "P-256",
                "x": _b64url_uint(nums.x),
                "y": _b64url_uint(nums.y),
            }]
        }

        jwks = self._jwks

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps(jwks).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self._httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.base_url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        self.issuer = f"{self.base_url}/auth/v1"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=2)

    def token(
        self,
        sub: str,
        *,
        exp: int | None = None,
        issuer: str | None = None,
        audience: str | None = AUDIENCE,
        email: str | None = None,
        user_metadata: dict | None = None,
        kid: str | None = None,
    ) -> str:
        payload = {
            "sub": sub,
            "role": "authenticated",
            "iss": self.issuer if issuer is None else issuer,
            "aud": audience,
            "exp": int(time.time()) + 3600 if exp is None else exp,
        }
        if email is not None:
            payload["email"] = email
        if user_metadata is not None:
            payload["user_metadata"] = user_metadata
        return jwt.encode(
            payload,
            self._private_key,
            algorithm="ES256",
            headers={"kid": self.kid if kid is None else kid},
        )

    def raw_token(self, payload: dict, *, kid: str | None = None) -> str:
        """Sign an arbitrary payload (used by missing/invalid-claim tests)."""
        return jwt.encode(
            payload,
            self._private_key,
            algorithm="ES256",
            headers={"kid": self.kid if kid is None else kid},
        )

    def __enter__(self):
        return self.start()

    def __exit__(self, exc_type, exc, tb):
        self.stop()
