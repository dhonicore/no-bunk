# Supabase credential rotation procedure

This procedure is **manual**. The application never rotates credentials itself.
Run it if any key has been exposed in a file, log, chat, screenshot, or build
artifact — and as a scheduled rotation for the service-role key.

Values are intentionally not documented here. Never paste a real key into a
repo, issue, or chat message.

## What to rotate

| Credential | Used by | Blast radius if leaked |
|---|---|---|
| Service-role key | `scripts/backfill_baseline_as_of.py` only | Bypasses RLS: full read/write of every table and every user |
| JWT signing secret | **No longer used by the app** (ES256 only). Legacy env var can be deleted | Forging HS256 tokens used to impersonate any user; now ignored |
| Publishable/anon key | Frontend and backend public reads | Public by design; rotate only if a *secret* key was mistaken for it |
| Supabase database password | Direct Postgres connections (RLS verifier CI) | Full DB access |

## Steps

1. **Supabase Dashboard → Project Settings → API**
   - Rotate the `service_role` key (or generate a new one) and store the new
     value only in the platform secret manager / your password manager.
    - Delete the legacy JWT secret from the project environment if present.
    - Confirm no `sb_secret_*` value remains anywhere in the repository:
      `python backend/scripts/scan_secrets.py`
    - This dashboard step cannot be automated from the repository. Until it is
      done, the old key remains valid even after it is removed from local files.

2. **Deployment platform (e.g. Render) → Environment**
   - Replace `SUPABASE_SERVICE_ROLE_KEY` with the new value (used only by the
     maintenance script, not by the running API).
   - **Remove `SUPABASE_JWT_SECRET`** entirely. The API rejects HS256 tokens;
     keeping the variable only creates confusion.
   - Set `CORS_ORIGINS` to the exact frontend origin(s), never `*`.
   - Confirm `SUPABASE_URL` and `SUPABASE_KEY` are platform-managed secrets,
     not committed files.

3. **CI → repository secrets**
   - Add `SUPABASE_DB_URL` (a direct Postgres connection string with a
     read-only role that can query `pg_policies`, `pg_class` and
     `information_schema`) so `verify_rls_policies.py` can run.
   - Never add the service-role key to CI: the verifier only reads catalog data.

 4. **Local working tree**
    - Delete or replace real values in `backend/.env` / `frontend/.env` with
      placeholders. Both files are gitignored; verify with
      `git ls-files | grep '\.env$'` (must print nothing).
    - File mode should be owner-only: `chmod 600 backend/.env frontend/.env`.
    - `backend/.env` now contains only the public URL/publishable key and
      **no** `SUPABASE_SERVICE_ROLE_KEY` / `SUPABASE_JWT_SECRET`. Supply the
      rotated service-role key only as an environment variable when running
      `scripts/backfill_baseline_as_of.py`, e.g.
      `SUPABASE_SERVICE_ROLE_KEY=... python scripts/backfill_baseline_as_of.py`.

 5. **Verify**
    - `python backend/scripts/scan_secrets.py` — scans tracked files,
      gitignored `.env`/key files on disk, and **all git history**. In CI the
      secret-scan job uses `fetch-depth: 0` so history is available.
    - `SUPABASE_DB_URL=... python backend/scripts/verify_rls_policies.py`
    - `cd backend && python -m pytest -q`

6. **Existing sessions**
   - Rotating the JWT secret (legacy) or service-role key does not invalidate
     Supabase Auth access tokens. If you also rotate the project's JWT signing
     keys, all users must sign in again.

## Legacy HS256 tokens are not accepted

The API verifies **only** ES256 tokens against the project's JWKS signing
keys. There is no shared-secret compatibility path and no configuration
value that can enable one. A Supabase project's public JWKS `kid` is a key
*identifier*, not an HMAC secret; confusing the two would let anyone forge
tokens. A historical local value named `SUPABASE_JWT_SECRET` matched the
public JWKS `kid` and could not have verified HS256 tokens — this is the
specific bypass this design eliminates.

Operational consequence: if the project ever issued HS256 access tokens,
those tokens are rejected and the affected users must sign in again to
obtain ES256 tokens. Confirm the algorithm from a fresh token header
(`alg`, `kid`) — never paste the token itself into logs or tickets.
Verify with `python -m pytest tests/test_auth.py -q`, which includes
negative tests for HS256, `alg=none`, missing `kid`, forged signatures,
wrong issuer/audience, expired tokens and missing `sub`.
