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

## Production preflight findings (2026-12-05)

Read-only inspection of the production database (11 users, 109 baselines,
114 attendance records, 33 timetable entries, 7 overrides, 6 events,
17 holidays, 6 phases):

- 013 is **not applied**; no duplicate `(user_id, subject_id, date)` rows
  exist, so the 013 unique-key swap is safe.
- 014 is **not applied**.
- No target, cancelled-status, session-count-bound or negative-baseline
  violations.
- 67 legacy baselines have `as_of_date IS NULL`; 014 allows these and uses
  `created_at` for the legacy overlap rule.
- **21 existing records are covered by their baseline** (all baseline
  `as_of_date = 2026-09-12`, record dates 2026-09-10..12). They are already
  excluded from totals by `record.date > as_of_date`, but 014 would reject
  future updates to them.
- **5 aggregate records have `session_count` 1 where the schedule has 2**
  (Java on 2026-09-11, 2026-09-18 ×2, 2026-09-25 ×2). One of these
  (2026-09-11) is also baseline-covered. The other four are active rows that
  undercount conducted attendance and would be rejected on update by 014.

A backup/restore rehearsal was performed in an isolated PostgreSQL service:
the dump restored with matching row counts and full-row hashes, and 013/014
applied successfully. The exact 014 audit then failed on the 21 covered
records and 5 session-count mismatches, so **014 was not applied to
production**. The temporary dump was deleted; it was never uploaded.

Rehearsal evidence (2026-12-05):

| Item | Value |
|---|---|
| Dump size | 47,824 bytes |
| Dump SHA-256 | `a9a461cfec597ec4ec39afad836a7e23c16a605ef9a17c6bac5c749254b8a348` |
| Restore comparison | passed (users 11, baselines 109, records 114, all shared-table counts) |
| 013/014 on restored copy | applied; schema readiness and RLS verification passed |
| Exact 014 audit | failed: 21 baseline-covered records, 5 session-count mismatches |
| Production migration | **not applied** |

### Required remediation before 014

Take a fresh verified backup first. Then, in order:

1. Apply 013 (safe; no duplicate-key blocker).
2. Apply 014 (creates the functions/triggers; existing rows are not
   retroactively validated).
3. Delete the 21 baseline-covered records. This does **not** change any
   attendance total because the app already excludes `date <= as_of_date`:

   ```sql
   -- Preview (must return 21 rows)
   SELECT r.id, r.subject_id, r.date
   FROM attendance_records r
   JOIN attendance_baselines b
     ON b.user_id = r.user_id AND b.subject_id = r.subject_id
   WHERE (b.as_of_date IS NOT NULL AND r.date <= b.as_of_date)
      OR (b.as_of_date IS NULL AND b.created_at IS NOT NULL
          AND r.date < (b.created_at AT TIME ZONE 'Asia/Kolkata')::date)
      OR (b.as_of_date IS NULL AND b.created_at IS NULL);

   -- Delete
   DELETE FROM attendance_records r
   USING attendance_baselines b
   WHERE b.user_id = r.user_id AND b.subject_id = r.subject_id
     AND ((b.as_of_date IS NOT NULL AND r.date <= b.as_of_date)
       OR (b.as_of_date IS NULL AND b.created_at IS NOT NULL
           AND r.date < (b.created_at AT TIME ZONE 'Asia/Kolkata')::date)
       OR (b.as_of_date IS NULL AND b.created_at IS NULL));
   ```

4. Correct the remaining four active Java rows. **This changes totals**:
   each row gains one conducted class (and one present if its status is
   present). Operator approval is required.

   ```sql
   -- Preview
   SELECT r.id, r.subject_id, r.date, r.status, r.session_count,
          public.nobunk_session_count(r.user_id, r.subject_id, r.date) AS scheduled
   FROM attendance_records r
   WHERE COALESCE((to_jsonb(r) ->> 'session_index')::int, 0) = 0
     AND r.session_count <> public.nobunk_session_count(
         r.user_id, r.subject_id, r.date
     );

   -- Correct
   UPDATE attendance_records r
   SET session_count = public.nobunk_session_count(
       r.user_id, r.subject_id, r.date
   )
   WHERE COALESCE((to_jsonb(r) ->> 'session_index')::int, 0) = 0
     AND r.session_count <> public.nobunk_session_count(
         r.user_id, r.subject_id, r.date
     );
   ```

5. Re-run the exact audit; it must pass:

   ```bash
   SUPABASE_DB_URL=... python backend/scripts/production_boundary_audit.py
   SUPABASE_DB_URL=... python backend/scripts/check_schema_readiness.py --require-013 --require-014
   SUPABASE_DB_URL=... python backend/scripts/verify_rls_policies.py --require-014
   curl -s https://nobunk-v2.onrender.com/api/ready
   ```

   `/api/ready` must report `"status":"ready"` and all capabilities true.

The `production-migrate` workflow implements the backup/restore/rehearsal and
the exact audit. Its `apply` mode refuses to proceed if the audit fails. It
does not perform the destructive remediation above; that remains an explicit
operator action after reviewing the previews.

## Production blocker (recorded, not resolved)

- No `SUPABASE_DB_URL`, service-role key or dashboard session is available in
  this environment.
- Therefore production schema, migration history and backup retention could
  not be inspected, and no production migration was applied.
- The repository-side bridge and readiness gate are in place; applying 013
  remains an operator action with the prerequisites above.
