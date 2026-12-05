# Migration 013 — per-slot attendance key

Status: **repository-verified on isolated PostgreSQL 17; NOT verified on the
production project.** This environment has no production database credentials,
no backup access and no Supabase dashboard access. Do not treat this document
as evidence that 013 is applied in production.

## What 013 changes

`attendance_records` currently has one row per `(user_id, subject_id, date)`.
A subject with two sessions on one day (Friday Java ×2) can only store one
mark. Migration 013:

1. adds `session_index INTEGER NOT NULL DEFAULT 0`
   (`0` = day aggregate, `>= 1` = one slot);
2. adds `CHECK (session_index BETWEEN 0 AND 7) NOT VALID`;
3. drops the old three-column unique constraint (resolved from the catalog,
   because 001 created it without an explicit name);
4. adds `UNIQUE (user_id, subject_id, date, session_index)`.

Existing rows keep their exact meaning (`session_index = 0`, aggregate).

## Lock and rewrite behaviour

- `ADD COLUMN ... DEFAULT 0` uses PostgreSQL's fast-default path (no table
  rewrite on PG 11+).
- Adding the unique constraint validates the table and takes an
  `ACCESS EXCLUSIVE` lock. The table is small for this product, but apply
  during a low-traffic window anyway.
- The whole file is one transaction. A failure rolls back every step.

## Prerequisites (all required)

1. **Recoverable backup.** Take a Supabase database backup (or PITR marker)
   immediately before applying. Separately export the affected table:

   ```sql
   copy (select * from attendance_records) to '/tmp/attendance_records.csv' csv header;
   ```

   For a local/self-managed database use `pg_dump --table=attendance_records`.
   Verify the backup is readable and contains the expected row count before
   proceeding.
2. **Inspect existing data.** The old unique key guarantees no duplicate
   `(user, subject, date)` rows, but confirm:

   ```sql
   select count(*) from attendance_records;
   select user_id, subject_id, date, count(*)
   from attendance_records
   group by 1,2,3 having count(*) > 1;   -- must return zero rows
   ```
3. **Compatibility.** This release keeps the pre-013 aggregate path working.
   Per-slot writes fail closed with 503 until 013 is applied. Deploy the
   backend before or after the migration; both orders are supported.
4. **Isolated rehearsal.** Apply the full migration chain to a disposable
   PostgreSQL 17 database and run:

   ```bash
   SUPABASE_DB_URL=... python backend/scripts/check_schema_readiness.py --require-013
   SUPABASE_DB_URL=... python backend/scripts/verify_rls_policies.py
   ```

   CI job `Migrations on isolated PostgreSQL` does this on every push.

## Apply

Run `backend/migrations/013_record_session_index.sql` in the Supabase SQL
editor (or `psql -v ON_ERROR_STOP=1 -f ...`). The file is idempotent: a second
run drops and re-adds the named constraint without changing data.

After applying, ask PostgREST to reload its schema cache:

```sql
notify pgrst, 'reload schema';
```

Supabase normally reloads automatically, but the explicit notify removes the
window where `/rest/v1` still rejects `session_index`.

## Verify

```sql
-- Column and bounds
select column_name, data_type, is_nullable, column_default
from information_schema.columns
where table_name = 'attendance_records' and column_name = 'session_index';

-- Exactly one unique key, including session_index
select conname, pg_get_constraintdef(oid)
from pg_constraint
where conrelid = 'attendance_records'::regclass and contype = 'u';

-- No old three-column key remains
select conname from pg_constraint
where conrelid = 'attendance_records'::regclass
  and contype = 'u'
  and pg_get_constraintdef(oid) not like '%session_index%';
```

Then:

```bash
SUPABASE_DB_URL=... python backend/scripts/check_schema_readiness.py --require-013
SUPABASE_DB_URL=... python backend/scripts/verify_rls_policies.py
curl -s https://<api-host>/api/ready
```

`/api/ready` must report `"status":"ready"` and
`"capabilities":{"per_slot_attendance":true}`. Before 013 it reports
`"status":"degraded"` with HTTP 200, which is the supported rolling-deploy
state.

## Rollback

013 is additive for existing rows. If the application must return to a
pre-013 build:

1. Deploy the pre-013 backend (it ignores `session_index`).
2. Do **not** drop the column while any per-slot rows exist; they would be
   lost. If no per-slot rows were written, the old key can be restored:

   ```sql
   alter table attendance_records
     drop constraint if exists attendance_records_user_subject_date_slot_key;
   alter table attendance_records
     add constraint attendance_records_user_subject_date_key
     unique (user_id, subject_id, date);
   ```

   This fails if per-slot duplicates exist — which is the correct fail-closed
   behaviour. Restore from the verified backup instead of deleting rows.

## Migration 014 — database-boundary rules (independent of 013)

`014_database_boundary_rules.sql` can be applied **before or after** 013. It
adds triggers/constraints that enforce the FastAPI write rules for direct
PostgREST clients:

- attendance date must be a real scheduled session (holiday/blackout/override/
  lab-batch aware), not covered by the subject baseline;
- aggregate `session_count` must match the schedule; slot rows cover one
  session; `cancelled` is server-managed;
- baseline cutoff cannot be in the future, cannot exceed scheduled sessions,
  and cannot cover existing records;
- `users.attendance_target` is restricted to 75/80/85; cohort changes must
  exist in the timetable; `onboarded` requires a baseline;
- clients cannot DELETE baselines.

It is pre-013 compatible (the trigger reads `session_index` from the row JSON
and treats a missing column as the aggregate path), so it can close the
direct-PostgREST bypass while 013 is still pending. Apply it after a verified
backup and run:

```bash
SUPABASE_DB_URL=... python backend/scripts/check_schema_readiness.py --require-014
SUPABASE_DB_URL=... python backend/scripts/verify_rls_policies.py --require-014
```

`/api/ready` reports `database_boundary_rules: false` and `degraded` until 014
is applied. The API remains functional (application validation still runs),
but direct PostgREST writes are not fully constrained.

## Production blocker (recorded, not resolved)

- No `SUPABASE_DB_URL`, service-role key or dashboard session is available in
  this environment.
- Therefore production schema, migration history and backup retention could
  not be inspected, and no production migration was applied.
- The repository-side bridge and readiness gate are in place; applying 013
  remains an operator action with the prerequisites above.
