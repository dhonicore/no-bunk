# Deployment configuration (manual checklist)

Nothing in this file is applied automatically. Use it to configure the
platform environment and to verify the deployed result.

## Backend environment (Render or equivalent)

| Variable | Required | Notes |
|---|---|---|
| `SUPABASE_URL` | yes | Project URL |
| `SUPABASE_KEY` | yes | Publishable/anon key, not a secret |
| `CORS_ORIGINS` | **yes in production** | Exact frontend origin(s), comma-separated. Never `*`. |
| `SUPABASE_SERVICE_ROLE_KEY` | no | Only for the one-off backfill script; do not give it to the running API |
| `ENVIRONMENT` | yes in production | Set to `production` to disable `/docs`, `/redoc`, `/openapi.json` |
| `TRUST_PROXY_HEADERS` | **yes behind a proxy** | Set `true` on Render/Vercel so rate limits key on the real client IP, not the proxy's. The rightmost XFF hop is used; the edge must append/overwrite it |
| `RATE_LIMIT_ENABLED` | no | Default `true`; per-minute throttling on `/api/*` |
| `RATE_LIMIT_PER_MINUTE` | no | Default `120` |
| `RATE_LIMIT_EXPENSIVE_PER_MINUTE` | no | Default `20`; applies to bulk attendance and baseline endpoints |
| `RATE_LIMIT_PER_USER` | no | Default `true`; key on verified JWT `sub`, IP for anonymous requests |
| `RATE_LIMIT_REDIS_URL` | **yes in multi-worker production** | Shared Redis backend (e.g. `redis://host:6379/0`). Without it the in-process bucket is NOT authoritative |
| `ENFORCE_HTTPS` | no | Set `true` to redirect http → https at the app layer when the proxy does not |
| `ALLOWED_HOSTS` | no | Comma-separated host allowlist; enables `TrustedHostMiddleware` |

### Rate-limit infrastructure

Render's `render.yaml` / dashboard for this service does not pin a replica or
worker count in the repository, so the effective limit of an in-process bucket
cannot be computed here: with **N** workers/replicas the observed limit is up
to **N ×** the configured value. In production either:

1. set `RATE_LIMIT_REDIS_URL` (recommended) — one shared atomic sliding window
   across all processes; if Redis is unreachable the API returns 503 rather
   than admitting unbounded traffic; or
2. keep an edge WAF/proxy rate limit as the authoritative control and treat the
   built-in limiter as best-effort only.

`/api/health` is exempt so platform health checks are never throttled.
`TRUST_PROXY_HEADERS` must be true only behind an edge that appends/overwrites
`X-Forwarded-For`; the rightmost hop is used so a client cannot rotate the
header to escape its bucket.

`app/core/config.py:32-57` rejects `*`, relative origins and origins with a
path/query. If `CORS_ORIGINS` is unset the app allows only localhost
development ports, so browser calls from a deployed frontend will fail.

**The deployed frontend origin is `https://nobunk.vercel.app`** (Vercel
project `frontend`, root directory `frontend`, production branch `main`).
`https://app.nobunk.com` / `https://www.nobunk.com` are only documentation
examples; `https://nobunk-v2.onrender.com` is the backend URL. The old
Vercel project `nobunk` is a legacy static deployment from
`attendease-frontend` and is not the production frontend.

Verify after deploy:

```bash
curl -i -X OPTIONS https://nobunk-v2.onrender.com/api/health \
  -H 'Origin: https://nobunk.vercel.app' \
  -H 'Access-Control-Request-Method: GET' \
  -H 'Access-Control-Request-Headers: authorization,content-type'
```

Expect `Access-Control-Allow-Origin: https://nobunk.vercel.app`,
`Access-Control-Allow-Methods: GET, POST, PATCH, DELETE, OPTIONS` and
`Access-Control-Allow-Headers: Authorization, Content-Type`.

## Frontend environment

`VITE_SUPABASE_URL`, `VITE_SUPABASE_ANON_KEY`, and `VITE_API_BASE` (backend
URL in production). The anon/publishable key is public by design.

## Health and readiness endpoints

`GET /api/health` is liveness only and intentionally returns only
`{"status": "ok"}`. It does not expose a version, commit SHA or host details.
Monitoring that previously read `commit` or `version` must use the platform's
deploy metadata instead.

`GET /api/ready` is readiness. It probes the database and required schema:

| Response | Meaning |
|---|---|
| 200 `{"status":"ready"}` | database reachable, required schema and 013 present |
| 200 `{"status":"degraded"}` | database reachable, pre-013 aggregate path supported; per-slot writes disabled |
| 503 `{"status":"not_ready"}` | database unreachable or a required schema object is missing |

Configure the Render health check path to `/api/ready` so an incompatible
release is not promoted. The pre-013 `degraded` state is deliberately 200:
rolling deploys must remain possible while migration 013 is pending. Use
`/api/health` for process liveness and `/api/ready` for traffic readiness.

## Observability

| Variable | Purpose |
|---|---|
| `SENTRY_DSN` | Backend error reporting. Inert when empty. PII/body/auth headers are scrubbed. |
| `VITE_SENTRY_DSN` | Frontend error reporting. Inert when empty. |
| `SERVER_TIMING_ENABLED` | Adds `Server-Timing: total;dur=ms` (default true). |

Every response carries `X-Request-ID`; the API emits one structured JSON
access line per request. Use the request ID from the UI `ref:` suffix to find
the exact request. See `backend/docs/OPERATIONS_RUNBOOK.md` for alerting,
backup/restore and incident procedures. Platform alerting and Supabase backup
retention must be verified in the dashboards; they are not configured by code.

## RLS state

Apply migrations in the order documented in `backend/README.md`, including
`011_drop_legacy_permissive_policies.sql`. Then run:

```bash
SUPABASE_DB_URL='postgresql://...' python backend/scripts/verify_rls_policies.py
```

A passing local test suite is **not** evidence about the deployed database.
