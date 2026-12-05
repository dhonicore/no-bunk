# Testing against a real database

## Unit/contract tests

```bash
cd backend && python -m pytest -q
```

These use in-memory fakes and cover the fail-closed read contract, schema
readiness, attendance math and route validation. They do not prove RLS,
constraints or PostgREST behaviour.

## Authenticated integration suite (real PostgreSQL + PostgREST)

`scripts/run_integration_tests.py` starts a disposable database, applies the
production migration chain, starts PostgREST, a JWKS proxy and the FastAPI
app, then runs `tests/integration`.

```bash
cd backend
python scripts/run_integration_tests.py \
  --db-url postgresql://postgres:postgres@127.0.0.1:5432/nobunk \
  --reset-db
```

Requirements: `psycopg`, `PyJWT`, `cryptography`, `httpx`, and podman or
docker (for PostgREST). `--reset-db` drops and recreates the target database;
never point it at production.

Covered:

- onboarding, cohort persistence and baseline persistence;
- Home/History marking, Present → Absent → Undo → reload;
- multi-session aggregate and per-slot rows;
- baseline boundaries;
- target changes and forecast targets;
- concurrent writes and duplicate requests (no double counting);
- cross-user isolation through the API and direct PostgREST/RLS;
- direct PostgREST business-rule bypass (baseline coverage, holidays,
  unscheduled sessions, session_count, target/cohort constraints, baseline
  deletion);
- schema compatibility (013 column and unique key).

CI runs this suite in the `integration-postgres` job.

## Post-deployment smoke test

`scripts/smoke_check.py` is read-only by default. With `--allow-write` it
performs one Present → verify → Undo cycle on a **disposable** account and
requires `NOBUNK_SMOKE_DISPOSABLE=1`.

```bash
NOBUNK_SMOKE_API_URL=https://nobunk-v2.onrender.com \
NOBUNK_SMOKE_TOKEN='<disposable access token>' \
python backend/scripts/smoke_check.py

NOBUNK_SMOKE_API_URL=... NOBUNK_SMOKE_TOKEN=... NOBUNK_SMOKE_DISPOSABLE=1 \
python backend/scripts/smoke_check.py --allow-write
```

The write path only chooses a class that is not already recorded and is after
the account's baseline cutoff. If no such class exists, it reports a
read-only pass instead of modifying anything. Never use a real student's
token.

## Production status

No production credentials or disposable production account are available in
this environment, so the post-deployment smoke test has **not** been run
against production. The integration suite has been run against an isolated
PostgreSQL 17 + PostgREST 12.2.12 environment.
