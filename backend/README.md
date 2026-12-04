# NoBunk backend

FastAPI service for the [NoBunk](../README.md) app. See the root README for product behaviour and deployment topology.

## Setup

CI and local runs use Python 3.14. `.python-version` is pinned to 3.14 to match CI; the pinned dependencies require 3.14.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Edit .env with your values
uvicorn app.main:app --reload   # http://localhost:8000
```

## Migrations (Supabase SQL Editor)

Apply in order, once, on a fresh project:

0. `000_full_reset.sql` is **quarantined**: it deletes all data and leaves RLS
   with no policies. It refuses to run unless explicitly opted in with
   `SET nobunk.allow_full_reset = 'I_DESTROY_DATA';`. Never use it on a real project.
1. `001_initial_schema.sql`
2. `002_dev_seed.sql`, `003_timetable_seed.sql` (dev only — quarantined: both
   refuse to run without `SET nobunk.allow_dev_seed = 'yes';`. Use only on a
   disposable database; fixture users use reserved `.invalid` emails)
3. `004_rls_policies.sql` is **quarantined**: it grants anon full write access to
   every table and refuses to run unless explicitly opted in with
   `SET nobunk.allow_dev_migration = 'yes';`. Never use it on production.
4. `005_rls_production.sql`
5. `006_baseline_as_of_date.sql`, `007_cancel_subject_override.sql`, `008_baseline_as_of_review.sql`
6. `009_shared_tables_read_only.sql` — shared config tables must stay SELECT-only for the public key
7. `010_record_session_count.sql` — required before the API writes `attendance_records.session_count`
8. `011_drop_legacy_permissive_policies.sql` — removes **all** `dev_all_*` / `shared_all_*` policies, including `dev_all_users`, `dev_all_baselines` and `dev_all_records`
9. `012_hardening.sql` — revokes TRUNCATE, forces RLS on user tables, caps `session_count`, and binds subjects to the user's semester
10. `013_record_session_index.sql` — adds `attendance_records.session_index` and swaps the unique key to `(user, subject, date, session_index)`. **Back up `attendance_records` first**; apply during a maintenance window, before deploying the backend that writes it.

`009` is safe to re-run, but it is **not sufficient recovery** if `004` was ever applied: it does not drop the three user-table dev policies. In that case run `011` (then re-run `009` if any `shared_read_*` policy was lost), and **re-apply `012` last**. `012` re-asserts every policy/grant/bound/trigger and is the authoritative final state, but it is order-dependent: deliberately re-running the quarantined `004` *after* `012` would recreate `dev_all_*` policies until `011`/`012` are applied again. `004` is dev-only and refuses to run without an explicit opt-in. Re-verify the live policy state with `scripts/verify_rls_policies.py` — passing tests do not prove the deployed database is safe.

`FORCE ROW LEVEL SECURITY` does not constrain Supabase's `postgres`/`service_role` roles, which carry `BYPASSRLS` by design. Keep privileged DB roles out of client-facing paths and use a least-privilege role for the CI verifier.

## Security checks

```bash
pip install -r requirements-dev.txt                   # runtime deps + pytest; CI uses this file
python scripts/scan_secrets.py                       # tracked/untracked/staged files, gitignored .env/key files, and full git history; never prints secret values
python scripts/check_migrations.py                   # authoritative migration order, guards, transactions and final-state re-assertion
SUPABASE_DB_URL=... python scripts/verify_rls_policies.py   # inspects live pg_policies
python -m pytest -q                                   # includes policy-verifier unit tests
```

Secret scan, tests, migration check and RLS preflight run in CI
(`.github/workflows/security.yml`). The RLS job needs a `SUPABASE_DB_URL`
repository secret and **fails closed** when it is absent.
Access tokens are verified as ES256 against Supabase JWT Signing Keys. The
shared-secret HS256 path has been **removed entirely**: no configuration
value can re-enable it, and a public JWKS `kid` can never be used as an HMAC
secret. See
`docs/CREDENTIAL_ROTATION.md` for the manual rotation procedure and
`docs/DEPLOYMENT_CONFIG.md` for the production CORS/health checklist. A
same-email conflict (HTTP 409) is resolved out of band using
`docs/MANUAL_merge_stale_user.md`.

## Structure

```
app/
├── main.py           # app factory, middleware, health endpoint
├── core/             # config, JWT auth, per-request Supabase client,
│                     # response headers, rate limiting, time helpers
├── models/           # Pydantic request/response schemas
├── routes/           # 13 API routers (users, attendance, dashboard,
│                     # forecast, timetable, onboarding, shared config reads)
└── services/         # attendance.py (pure math), semester.py (DB context
                      # and cache), target.py, baseline_backfill.py
migrations/           # ordered SQL; 000/002/003/004 are quarantined dev-only
scripts/              # migration, secret and live-RLS verification
tests/                # pytest suite (offline fakes, no live DB required)
docs/                 # rotation, deployment, manual merge runbook, RLS query
```
