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

### Confirmed cause: 21 baseline-covered records

All 21 are aggregate records on 2026-09-10..12. Their baselines were created
on **2026-09-14** with `as_of_date = 2026-09-12`; the records were created on
**2026-09-24**, after the baseline. For every affected subject, baseline
`conducted` equals `nobunk_scheduled_count_through(as_of_date)`:

| Subject | Baseline conducted | Scheduled through cutoff | Covered records |
|---|---:|---:|---:|
| DDCO | 4 | 4 | 4 |
| DSA | 4 | 4 | 4 |
| Math | 3 | 3 | 3 |
| OS | 3 | 3 | 3 |
| Java | 3 | 3 | 2 |
| TYL – Technical Training | 2 | 2 | 2 |
| DSA Lab | 1 | 1 | 1 |
| Project Management Lab | 1 | 1 | 1 |
| TYL L3 | 1 | 1 | 1 |

These are post-baseline duplicates: the baseline already includes those
dates, and the app excludes the records from every total via
`record.date > as_of_date`. They are not evidence of unrecorded attendance.
The remediation archives them in a non-public schema before deleting them;
deletion does not change any attendance total.

### Confirmed cause: 5 session_count mismatches

The timetable has two Java sessions on Friday. The records are aggregate rows
(`session_index = 0`) with `session_count = 1` while the schedule has 2:

| Date | Status | Covered by baseline | Action |
|---|---|---|---|
| 2026-09-11 | absent | yes | deleted with the 21 duplicates |
| 2026-09-18 | present | no | correct to 2 |
| 2026-09-18 | absent | no | correct to 2 |
| 2026-09-25 | present | no | correct to 2 |
| 2026-09-25 | absent | no | correct to 2 |

These are genuine legacy weighting errors: the current engine and UI treat a
double-session day as one markable row weighted by the number of sessions.
The four active corrections align the stored weight with the schedule.

### Sanitized impact of the four active corrections

| User | Target | Metric | Before | After | Delta |
|---|---:|---|---:|---:|---:|
| Affected user 1 | 75 | Overall conducted / present | 79 / 58 | 81 / 59 | +2 / +1 |
| Affected user 1 | 75 | Overall percentage | 73.4% | 72.8% | −0.6 pp |
| Affected user 1 | 75 | Overall safe bunks | 0 | 0 | 0 |
| Affected user 1 | 75 | Java conducted / present | 9 / 6 | 11 / 7 | +2 / +1 |
| Affected user 1 | 75 | Java percentage | 66.7% | 63.6% | −3.1 pp |
| Affected user 1 | 75 | Java below target | yes | yes | — |
| Affected user 2 | 85 | Overall conducted / present | 61 / 58 | 63 / 59 | +2 / +1 |
| Affected user 2 | 85 | Overall percentage | 95.1% | 93.7% | −1.4 pp |
| Affected user 2 | 85 | Overall safe bunks | 7 | 6 | −1 |
| Affected user 2 | 85 | Java conducted / present | 8 / 7 | 10 / 8 | +2 / +1 |
| Affected user 2 | 85 | Java percentage | 87.5% | 80.0% | −7.5 pp |
| Affected user 2 | 85 | Java below target | no | **yes** | status change |

The labels are sanitized. The correction is more accurate but changes affected user 2's
Java subject from above-target to below-target; operator approval is required.

### Remediation and rehearsal

The remediation is `backend/migrations/remediation/2026-12-05_boundary_cleanup.sql`:

- transactional and idempotent;
- asserts exactly 21 covered duplicates and 4 active mismatches before writing;
- archives the 21 rows in `remediation.attendance_records_archive_20261205`
  (non-public schema, no PostgREST exposure) before deleting them;
- archives old/new `session_count` values in
  `remediation.attendance_session_count_corrections_20261205`;
- verifies zero remaining violations before commit.

The emergency rollback is
`backend/migrations/remediation/2026-12-05_boundary_cleanup_rollback.sql`. It
re-inserts the archived rows and restores the old session counts using
`session_replication_role = replica` (superuser), because the archived rows
intentionally violate the 014 baseline rule. Preferred rollback remains a
full restore of the verified backup.

Rehearsal against a fresh isolated production copy (`rehearse-remediation`
mode) passed:

| Check | Result |
|---|---|
| Backup/restore comparison | passed (47,824-byte dump, SHA-256 `a9a461cf...`) |
| 013/014 on restored copy | applied; schema and RLS passed |
| Archived records | 21 |
| Session-count corrections | 4 |
| Exact 014 audit after remediation | all zero |
| Second remediation run | idempotent |
| Rollback | original totals restored; 21/5 audit failures return |
| Re-apply after rollback | audit clean again |
| Changed users | exactly 2; +4 conducted, +2 present |

### Backup retention and locking

- The workflow creates a fresh `pg_dump` of the `public` schema and restores
  it into an isolated PostgreSQL service before applying anything. The
  plaintext dump stays on the ephemeral runner and is deleted at the end. It
  is **never uploaded**. When the `BACKUP_PASSPHRASE` environment secret is
  configured, the workflow uploads only an openssl-encrypted copy
  (`production.dump.enc`, AES-256-CBC/PBKDF2) as a 30-day workflow artifact
  for restore if Supabase managed backups are unavailable. Without that
  secret there is no durable artifact — confirm Supabase PITR before apply.
- The runner dump is a verification backup, not a durable production backup
  unless the encrypted artifact is present. Before approving apply, confirm
  that Supabase PITR or a scheduled backup is available and retained for the
  full migration/verification window, or confirm the encrypted artifact from
  a fresh `rehearse-remediation` run. If neither can be verified, do not
  apply. Decrypt offline with:
  `openssl enc -d -aes-256-cbc -pbkdf2 -pass env:BACKUP_PASSPHRASE
  -in production.dump.enc -out production.dump`.
- The workflow uses `concurrency: production-migration` (no overlapping runs)
  and sets `lock_timeout = 10s` / `statement_timeout = 60s` for 013, 014 and
  the remediation. A lock conflict aborts the transaction rather than waiting
  indefinitely.
- The operator `writes_frozen` boolean and Render scale-to-zero do **not**
  block direct PostgREST writes. The workflow additionally enforces a
  DB-level freeze in `apply` mode: `production_write_freeze.py --freeze`
  revokes INSERT/UPDATE/DELETE/TRUNCATE on the three user-owned tables from
  `anon, authenticated` (SELECT stays for verification). The migration runs
  as postgres/service_role and is unaffected. Quiescence is snapshotted
  after the freeze and compared before apply; the freeze is released with
  `if: always()` even when apply fails.
- 013, 014 and the remediation each run in their own transaction (not atomic
  as a trio). All three are idempotent. A partial application is recovered
  by re-running `apply`: `production_migration_state.py` reports
  `has_013/has_014` before and after, and verification fails loudly until
  the full end state is reached. Tested partial states: 013-only reports
  `fully_applied: false`; re-apply converges.
- The remediation archives deleted rows and old session counts in the
  non-public `remediation` schema. The emergency rollback requires a
  superuser connection because it bypasses the 014 triggers; the preferred
  rollback is restoring the verified backup.
- The `production-database` environment has a branch policy but no required
  reviewer. The explicit `APPLY_013_014_AND_REMEDIATION` confirmation is the
  operator approval control; do not share or automate it.

### Operator sequence

1. **Approve the data remediation** (21 duplicate deletions + 4 session-count
   corrections, with the impact table above).
2. Add the `BACKUP_PASSPHRASE` secret to the `production-database`
   environment (used only for `openssl enc -aes-256-cbc -pbkdf2`; never
   logged). Without it there is no durable encrypted backup artifact.
3. Re-run `production-migrate` in `rehearse-remediation` mode for a fresh
   backup/restore and rehearsal. Confirm the encrypted artifact is present
   when the secret is configured.
4. Run `production-migrate` in `apply` mode with
   `confirm=APPLY_013_014_AND_REMEDIATION` and `writes_frozen=true`. The workflow:
    - creates and verifies a fresh logical backup (plus the encrypted
      artifact when the secret exists);
    - restores it into an isolated PostgreSQL service and compares counts and
      full-row hashes;
    - applies the DB-level write freeze (blocks direct PostgREST writes),
      then snapshots quiescence;
    - applies 013/014 and rehearses the remediation on the restored copy;
    - checks fresh production preflight, quiescence and pre-apply migration
      state;
    - applies 013/014 and the remediation to production (idempotent;
      partial state is recovered by re-running apply);
    - runs the exact 014 audit, schema readiness, RLS verification,
      post-apply migration state and `/api/ready`;
    - releases the write freeze even on failure and deletes the plaintext
      dump.
5. If any step fails, stop. The freeze is already released by the workflow.
   Restore the verified backup or run the targeted rollback SQL with explicit
   approval. Check `production_migration_state.py` output to identify a
   partial application, then re-run `apply` to converge.
6. Run the authenticated disposable-account smoke test (see below).
7. Activate Sentry and alerts (see `OPERATIONS_RUNBOOK.md`).

The workflow never uploads the plaintext dump. It is deleted after the
verification window. Durable retention is the encrypted artifact (when the
secret exists) plus Supabase PITR/backups; confirm at least one before
apply.

### Authenticated smoke test

```bash
NOBUNK_SMOKE_API_URL=https://nobunk-v2.onrender.com \
NOBUNK_SMOKE_TOKEN='<disposable access token>' \
python backend/scripts/smoke_check.py

NOBUNK_SMOKE_API_URL=https://nobunk-v2.onrender.com \
NOBUNK_SMOKE_TOKEN='<disposable access token>' \
NOBUNK_SMOKE_DISPOSABLE=1 \
python backend/scripts/smoke_check.py --allow-write
```

The write path marks an unrecorded class after the baseline cutoff, verifies
it, undoes it, and verifies it is gone. Delete the disposable account after.

### Sentry activation

No `SENTRY_DSN` / `VITE_SENTRY_DSN` is configured, so Sentry is installed but
inert. Create the two projects, set the DSNs on Render/Vercel, redeploy, send
a test event, and create the alert rules in `OPERATIONS_RUNBOOK.md`. Do not
claim activation until a test event is visible.

## Production blocker (recorded, not resolved)

- No `SUPABASE_DB_URL`, service-role key or dashboard session is available in
  this environment.
- Therefore production schema, migration history and backup retention could
  not be inspected, and no production migration was applied.
- The repository-side bridge and readiness gate are in place; applying 013
  remains an operator action with the prerequisites above.
