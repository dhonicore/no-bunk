# Operations runbook — observability, backups and incident response

Status: the code and procedures below are implemented and tested locally.
**Production monitoring, alerting and Supabase backups are NOT verified as
active** because this environment has no Supabase dashboard, Render/Vercel
account access or production credentials. Treat every production claim as
unverified until an operator completes the checklist.

## 1. What the application emits

### Structured request log

Every HTTP response carries `X-Request-ID` (client-supplied only when it is a
safe 8–64 character token, otherwise generated). The API logs one JSON line
per request:

```json
{"event":"request","request_id":"...","method":"GET","path":"/api/home","status":200,"duration_ms":412.3}
```

Query strings, headers, JWTs, cookies, emails, names and attendance rows are
never logged. The path may contain a semester UUID (configuration data).

### Server-Timing

`Server-Timing: total;dur=<ms>` is present on API responses when
`SERVER_TIMING_ENABLED=true` (default). It is dominated by Supabase round
trips and is the quickest way to separate app time from DB time.

### Sentry (optional)

- Backend: set `SENTRY_DSN`. `sentry-sdk` is pinned in `requirements.txt`.
  `send_default_pii=False`, request bodies are disabled, and Authorization/
  API-key/cookie headers are scrubbed in `before_send`.
- Frontend: set `VITE_SENTRY_DSN`. `@sentry/react` is dynamically imported;
  the login route stays small when the DSN is unset. Request bodies, cookies
  and auth headers are scrubbed.
- Release is the build SHA (`BUILD_SHA`), environment is `ENVIRONMENT` /
  Vite mode.

### Platform metrics

Use the existing platform dashboards rather than adding a metrics stack:

- Render: CPU, memory, request rate, latency, 5xx rate, instance restarts.
- Vercel: edge requests, cache hit rate, function errors (if any).
- Supabase: database CPU, memory, connections, slow queries, disk.
- Sentry: error rate and stack traces.

No Prometheus/Redis/Kubernetes stack is required at this scale.

## 2. Investigating a failed attendance request

1. Ask for the `ref:` value shown in the UI error (the request ID). If the
   response never arrived, use the time and the user's section/batch.
2. Search API logs for `"request_id":"<id>"`. The access line gives method,
   path, status and duration.
3. If status is 503/504, check `/api/ready`:
   - `not_ready` + `database: unavailable` → Supabase/PostgREST outage or
     network path from Render.
   - `not_ready` + `database: ok` → required schema object missing; compare
     `schema_version` and run `check_schema_readiness.py`.
   - `degraded` → 013/014 not applied; aggregate attendance still works,
     per-slot writes and/or DB-boundary rules are limited.
4. If status is 500, search for `dependency failure request_id=...` or
   `Unhandled exception request_id=...`. The log contains the exception type,
   never the raw DB message or token.
5. For a suspected double-count or missing mark, inspect the user's rows
   (service-role/SQL editor, never in application logs):
   ```sql
   select id, subject_id, date, status, session_count, session_index
   from attendance_records
   where user_id = '<uuid>'
   order by date desc;
   ```
   Compare with `attendance_baselines.as_of_date` and the timetable.
6. For an ambiguous write (timeout/5xx), the client refetches authoritative
   state. If the row exists, the write committed; do not ask the user to
   re-mark. If it does not, a retry is safe because the natural key is
   idempotent.
7. Check Sentry for the same release SHA. A release mismatch means Render or
   Vercel is serving a stale deploy; use `/api/version` (authenticated) and
   `window.__NOBUNK_SHA__`.

### Sentry activation (operator action; not active in this environment)

No `SENTRY_DSN` / `VITE_SENTRY_DSN` is configured in the repository or the
available GitHub environments, so Sentry is **installed but inert**. To
activate it:

1. Create two Sentry projects: `nobunk-backend` (Python/FastAPI) and
   `nobunk-frontend` (React).
2. Set `SENTRY_DSN` on the Render backend service.
3. Set `VITE_SENTRY_DSN` on the Vercel frontend project.
4. Redeploy both. The backend release is `BUILD_SHA`; the frontend release is
   the Vite build SHA.
5. Send a test event from each Sentry project (or trigger a controlled
   staging error) and confirm it arrives with the expected release and
   environment.
6. Create these alert rules:
   - new issue in `production`;
   - error rate > 1% for 5 minutes;
   - p95 transaction duration > 3 s for 10 minutes (if tracing is enabled);
   - any event containing `DependencyUnavailable` / `AmbiguousWriteError`.
7. Confirm the event payload has no `Authorization`, `apikey`, cookie or
   request body. The `scrub_sentry_event` helper is covered by
   `tests/test_observability.py`.

Do not claim Sentry is active until a test event is visible in the project.

## 3. Alerting checklist (operator action)

Configure these in the platform dashboards; none are active by default:

- Render health check path: `/api/ready` (200 ready/degraded, 503 not ready).
- Render alert: 5xx rate > 2% for 5 minutes; p95 latency > 3 s for 10 minutes;
  instance restarts > 0.
- Render alert: CPU > 80% or memory > 85% for 10 minutes.
- Supabase alert: connection count > 80% of the plan limit; disk > 80%;
  slow queries > 2 s.
- Sentry alert: new issue or error rate spike, filtered to the production
  environment and current release.
- Uptime check: `GET /api/health` every 5 minutes from an external monitor
  (this is liveness only; pair it with `/api/ready`).
- Vercel: deployment failure notification and 5xx alert if available.

Record the alert destination and on-call owner in the team's operations doc.

## 4. Supabase backups — verify before claiming coverage

In the Supabase dashboard, confirm for the production project:

1. **Database → Backups**: are scheduled backups present? What is the
   retention window? What is the latest successful backup timestamp?
2. **Point-in-time recovery (PITR)**: is it enabled? What is the recovery
   window? PITR is a paid add-on on many plans.
3. **Plan limits**: backup retention and restore options differ by plan.
4. **Storage**: are any attendance-related objects stored outside Postgres?
   (NoBunk stores attendance in Postgres only.)

Record the answers and the date checked. Until then:

- Assume **RPO up to 24 hours** if only daily backups exist.
- Assume **RPO of minutes** only if PITR is confirmed enabled.
- **RTO** depends on database size and the Supabase restore path; measure it
  with the rehearsal below and add operator time.

### Isolated restore rehearsal (performed)

`scripts/verify_backup_restore.py` dumps a source database with `pg_dump`,
restores into a fresh target, and compares row counts plus the 013 column/key
and 014 trigger. It refuses production-looking targets and requires
`--allow-destructive`.

Measured on the local PostgreSQL 17 test database (tiny fixture, **not**
production-representative):

| Metric | Value |
|---|---|
| Dump size | 65,153 bytes |
| Dump time | 0.20 s |
| Restore time | 0.28 s |
| Tables compared | 10 |
| Rows compared | 9 |
| Verification | passed (counts, `session_index`, unique key, `trg_records_validate`) |

Re-run against a production-sized copy in an isolated project to get a real
RTO. Do not restore over production to "test" the procedure.

## 5. Backup and restore procedure

### Before a risky migration

1. Confirm the latest Supabase backup/PITR marker is recent and restorable.
2. Export the affected table (at minimum):
   ```sql
   copy (select * from attendance_records) to '/tmp/attendance_records.csv' csv header;
   ```
   Or `pg_dump --table=attendance_records --format=custom`.
3. Record the row count and a checksum:
   ```sql
   select count(*), md5(string_agg(id::text, ',' order by id)) from attendance_records;
   ```
4. Store the dump outside the repository (never commit dumps).

### Restore to an isolated environment

1. Create a disposable Supabase project or PostgreSQL database.
2. Restore the dump:
   ```bash
   pg_restore --no-owner --dbname "$TARGET_URL" backup.dump
   ```
3. Apply/verify the migration chain and RLS:
   ```bash
   SUPABASE_DB_URL="$TARGET_URL" python backend/scripts/check_schema_readiness.py --require-013 --require-014
   SUPABASE_DB_URL="$TARGET_URL" python backend/scripts/verify_rls_policies.py --require-014
   ```
4. Compare row counts and spot-check a known user's attendance.
5. Point a staging API at the restored database and run the read-only smoke
   test:
   ```bash
   NOBUNK_SMOKE_API_URL=... NOBUNK_SMOKE_TOKEN=... python backend/scripts/smoke_check.py
   ```
6. Only after verification should production traffic be moved.

### Production restore (operator, last resort)

1. Announce a write freeze; stop Render traffic or put the API in maintenance.
2. Restore the chosen backup/PITR point in Supabase.
3. Verify schema/RLS with the scripts above.
4. Deploy the matching backend/frontend release (check `/api/version` SHA).
5. Run the read-only smoke test, then the write cycle on a disposable account.
6. Re-enable traffic and monitor 5xx/latency for 30 minutes.

## 6. Known production blockers

- No production Supabase dashboard/credentials: backup availability,
  retention and PITR are **unverified**.
- No Render/Vercel account access: alerting and uptime checks are **not
  configured** by this change.
- No production disposable account: the post-deployment write smoke test has
  **not** been run against production.
- Migrations 013 and 014 are **not applied** in production from this
  environment. 014 is pre-013 compatible and can be applied first to close the
  direct-PostgREST bypass; see `MIGRATION_013_RUNBOOK.md`.
