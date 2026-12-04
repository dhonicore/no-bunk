"""Seed a disposable Supabase Auth user for Playwright e2e.

Creates ONE user (or reuses it by email) on an EXPLICITLY allowlisted
test project only. Refuses to run against any other Supabase URL, so a
copy-paste of prod credentials can never create e2e users in prod.

Usage:
  SUPABASE_URL=... SUPABASE_SERVICE_ROLE_KEY=... E2E_ALLOWED_PROJECT_REF=... \
    python backend/scripts/seed_e2e_user.py --email e2e+nobunk@example.com

CI must NEVER receive the service-role key: run this script locally (or in
a trusted admin job), then give CI only the seeded user's email/password
so it can mint its own short-lived session token. Never commit keys.

Requires `supabase` (already in requirements.txt). Prints JSON:
  {"user_id": "...", "email": "..."}
The token is short-lived; the Playwright global-setup exchanges it or
injects it as localStorage for login-via-session-token (no Google OAuth).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from urllib.parse import urlsplit


def _project_ref(url: str) -> str:
    try:
        host = urlsplit(url).hostname or ""
        return host.split(".")[0]
    except Exception:
        return ""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--email", default="e2e+nobunk@example.com")
    parser.add_argument("--password", default="e2E-Test-Pass-123!")
    args = parser.parse_args()

    url = os.getenv("SUPABASE_URL", "")
    service_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
    allowed_ref = os.getenv("E2E_ALLOWED_PROJECT_REF", "")
    if not url or not service_key:
        print("Set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY", file=sys.stderr)
        return 2
    if not allowed_ref:
        print("Refusing: set E2E_ALLOWED_PROJECT_REF to the test project ref", file=sys.stderr)
        return 2
    if _project_ref(url) != allowed_ref:
        print(
            f"Refusing: SUPABASE_URL project ref {_project_ref(url)!r} != "
            f"E2E_ALLOWED_PROJECT_REF {allowed_ref!r}. Use a separate test project.",
            file=sys.stderr,
        )
        return 2

    try:
        from supabase import create_client
    except Exception as e:
        print(f"supabase-py not installed: {e}", file=sys.stderr)
        return 2

    admin = create_client(url, service_key)
    # Create-or-get: sign_up is idempotent-ish; duplicate returns the user.
    try:
        created = admin.auth.admin.create_user(
            {"email": args.email, "password": args.password, "email_confirm": True}
        )
        user_id = created.user.id
    except Exception:
        users = admin.auth.admin.list_users().users or []
        match = [u for u in users if getattr(u, "email", "") == args.email]
        if not match:
            raise
        user_id = match[0].id

    print(json.dumps({"user_id": user_id, "email": args.email, "note": "sign in with password to mint a session token for Playwright"}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
