"""Build/deploy metadata without leaking it to unauthenticated callers.

Reads the deployed commit SHA from the platform-injected env vars:
  - Render:  RENDER_GIT_COMMIT
  - Vercel:  VERCEL_GIT_COMMIT_SHA
  - Generic: GIT_SHA / GIT_COMMIT

Falls back to "unknown" (prod without git metadata) or "dev" (local).
The SHA is exposed ONLY via the authenticated GET /api/version endpoint
(see app/main.py), never via the public /api/health body.
"""

import os


def _from_env() -> str:
    for key in ("RENDER_GIT_COMMIT", "VERCEL_GIT_COMMIT_SHA", "GIT_SHA", "GIT_COMMIT"):
        value = (os.getenv(key) or "").strip()
        if value:
            return value
    return ""


BUILD_SHA: str = _from_env() or "unknown"

APP_VERSION = "2.0.0"
